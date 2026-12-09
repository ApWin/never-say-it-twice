"""Where the plugin keeps things, and how it writes them safely.

- .claude/nsit/ledger.json   the source of truth (committed with the project)
- .claude/nsit/runtime/      recent prompts, failures and successes, processed event ids (git-ignored)

Every write: takes a file lock, scrubs secrets, writes to a temp file and renames it into place.
The ledger carries a schema version and a generation number that every generated file is stamped with.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import fcntl
import hashlib
import json
import os
import subprocess
import tempfile
import time

from scrub import scrub_obj

SCHEMA = 1
RUNTIME_CAPS = {"prompts": 30, "failures": 40, "successes": 60, "seen": 600}


# ---------- paths ----------

def git(root: str, *args: str, timeout: float = 5.0) -> str | None:
    try:
        out = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip()


def project_root(start: str | None = None) -> str:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and os.path.isdir(env) and not start:
        return os.path.realpath(env)
    start = start or os.getcwd()
    top = git(start, "rev-parse", "--show-toplevel")
    return os.path.realpath(top or start)


def nsit_dir(root: str) -> str:
    return os.path.join(root, ".claude", "nsit")


def runtime_dir(root: str) -> str:
    return os.path.join(nsit_dir(root), "runtime")


def ensure_dirs(root: str) -> None:
    os.makedirs(runtime_dir(root), exist_ok=True)
    gi = os.path.join(nsit_dir(root), ".gitignore")
    if not os.path.exists(gi):
        atomic_write(gi, "# never-say-it-twice: per-machine working state, not shared\nruntime/\n.lock\n")


# ---------- time ----------

def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")


_LETTERS = str.maketrans("0123456789", "ghijklmnop")


def short_hash(*parts: str, n: int = 8) -> str:
    """A short stable id in letters only (a-p): ids never contain digit runs, so a numeric PIN searched for in the
    plugin's files can't turn up inside one by chance."""
    return hashlib.sha1("\x1f".join(parts).encode("utf-8", "ignore")).hexdigest()[:n].translate(_LETTERS)


# ---------- safe writes ----------

def atomic_write(path: str, text: str) -> None:
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".nsit-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:  # a lone surrogate can't crash a hook
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


@contextlib.contextmanager
def file_lock(root: str, timeout: float = 15.0):
    ensure_dirs(root)
    path = os.path.join(nsit_dir(root), ".lock")
    fh = open(path, "a+")
    deadline = time.time() + timeout
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if time.time() > deadline:
                fh.close()
                raise TimeoutError("never-say-it-twice: ledger is locked by another process")
            time.sleep(0.05)
    try:
        yield
    finally:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


# ---------- ledger and runtime ----------

def empty_ledger() -> dict:
    return {"schema": SCHEMA, "generation": 0, "next_id": 1, "rules": []}


def ledger_path(root: str) -> str:
    return os.path.join(nsit_dir(root), "ledger.json")


def load_ledger(root: str) -> dict:
    led = read_json(ledger_path(root), None)
    if not isinstance(led, dict) or "rules" not in led:
        return empty_ledger()
    if led.get("schema", 1) > SCHEMA:
        raise RuntimeError("never-say-it-twice: ledger was written by a newer version of the plugin")
    led.setdefault("generation", 0)
    led.setdefault("next_id", len(led["rules"]) + 1)
    led["schema"] = SCHEMA
    return led


def empty_runtime() -> dict:
    return {"prompts": [], "failures": [], "successes": [], "seen": [], "stale": [], "repairs": [], "prompted": []}


def runtime_path(root: str) -> str:
    return os.path.join(runtime_dir(root), "state.json")


def load_runtime(root: str) -> dict:
    rt = read_json(runtime_path(root), None)
    base = empty_runtime()
    if isinstance(rt, dict):
        base.update(rt)
    return base


def _cap_runtime(rt: dict) -> None:
    for key, cap in RUNTIME_CAPS.items():
        if isinstance(rt.get(key), list) and len(rt[key]) > cap:
            rt[key] = rt[key][-cap:]


def save_runtime(root: str, rt: dict) -> None:
    _cap_runtime(rt)
    atomic_write(runtime_path(root), json.dumps(scrub_obj(rt, root), indent=1, ensure_ascii=False))


def save_ledger(root: str, led: dict) -> None:
    led["generation"] = int(led.get("generation", 0)) + 1
    clean = scrub_obj(led, root)
    led.clear()
    led.update(clean)  # what is rendered afterwards is the scrubbed ledger
    atomic_write(ledger_path(root), json.dumps(led, indent=2, ensure_ascii=False) + "\n")


@contextlib.contextmanager
def transaction(root: str, render_after: bool = True):
    """Lock, load ledger and runtime, yield them, save whatever changed, regenerate views if needed."""
    with file_lock(root):
        led = load_ledger(root)
        rt = load_runtime(root)
        before_led = json.dumps(led, sort_keys=True)
        before_rt = json.dumps(rt, sort_keys=True)
        yield led, rt
        if json.dumps(led, sort_keys=True) != before_led:
            save_ledger(root, led)
        if json.dumps(rt, sort_keys=True) != before_rt:
            save_runtime(root, rt)
        if render_after:
            import render  # late import: render depends on store

            render.ensure_rendered(root, led)


# ---------- event idempotency ----------

def seen_before(rt: dict, event_id: str | None) -> bool:
    """True if this event id was already processed; records it otherwise."""
    if not event_id:
        return False
    if event_id in rt["seen"]:
        return True
    rt["seen"].append(event_id)
    return False


def new_rule_id(led: dict) -> str:
    n = int(led.get("next_id", 1))
    led["next_id"] = n + 1
    return "r-%04d" % n


def find_rule(led: dict, rid: str) -> dict | None:
    for r in led["rules"]:
        if r.get("id") == rid:
            return r
    return None


LIVE = ("active", "unresolved")


def live_rules(led: dict) -> list:
    return [r for r in led["rules"] if r.get("status") in LIVE]
