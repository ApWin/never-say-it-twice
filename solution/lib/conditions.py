"""End conditions a rule can carry, and how they are checked against the repository.

    merged:<branch>          the branch is merged into the default branch
    tag:<pattern>            a git tag matching the pattern exists (e.g. tag:v2.*)
    date:<YYYY-MM-DD>        the date has been reached
    exists:<path>            the path exists
    gone:<path>              the path no longer exists
    contains:<file>:<text>   the file contains the text (e.g. contains:CHANGELOG.md:## 2.0.0)

Anything else is kept as plain text: the rule then stays in force, marked unresolved, until the person ends it.
Each check answers "met", "not_met" or "unknown" with a one-line reason.
"""
from __future__ import annotations

import fnmatch
import os
import re

from store import git, today

KINDS = ("merged", "tag", "date", "exists", "gone", "contains")


def parse(raw: str | None) -> dict | None:
    if not raw:
        return None
    raw = raw.strip()
    m = re.match(r"^(merged|tag|date|exists|gone|contains):(.+)$", raw)
    if not m:
        return {"kind": "text", "arg": raw, "raw": raw}
    kind, arg = m.group(1), m.group(2).strip()
    if kind == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", arg):
        return {"kind": "text", "arg": raw, "raw": raw}
    return {"kind": kind, "arg": arg, "raw": raw}


def describe(until: dict | None) -> str:
    if not until:
        return ""
    k, a = until["kind"], until["arg"]
    return {
        "merged": "until branch `%s` is merged" % a,
        "tag": "until a release tag `%s` exists" % a,
        "date": "until %s" % a,
        "exists": "until `%s` exists" % a,
        "gone": "until `%s` is removed" % a,
        "contains": "until `%s` mentions %s" % tuple(a.split(":", 1)) if ":" in a else "until " + a,
    }.get(k, "until " + a + " (can't be checked automatically)")


def default_branch(root: str) -> str | None:
    ref = git(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    if ref:
        return ref.rsplit("/", 1)[-1]
    for name in ("main", "master", "trunk", "develop"):
        if git(root, "rev-parse", "--verify", "--quiet", "refs/heads/" + name):
            return name
    return git(root, "rev-parse", "--abbrev-ref", "HEAD")


def _branch_tip(root: str, branch: str) -> str | None:
    for ref in ("refs/heads/" + branch, "refs/remotes/origin/" + branch):
        sha = git(root, "rev-parse", "--verify", "--quiet", ref)
        if sha:
            return sha
    return None


def _is_merged(root: str, branch: str) -> tuple:
    base = default_branch(root)
    if not base:
        return None, "no default branch"
    if branch == base:
        return None, "the branch is the default branch"
    tip = _branch_tip(root, branch)
    if tip:
        out = git(root, "merge-base", "--is-ancestor", tip, base)
        merged = out is not None  # git prints nothing; exit 0 means ancestor
        return merged, tip
    found = git(root, "log", base, "--merges", "-n", "1", "--format=%h %s", "--grep", branch, "--fixed-strings")
    if found:
        return True, "merge commit " + found.split(" ", 1)[0]
    return None, "branch `%s` not found and no merge commit mentions it" % branch


def snapshot(until: dict | None, root: str) -> dict | None:
    """Record the state at the moment the rule is made, so a branch that is already
    level with main (no commits yet) is not mistaken for merged."""
    if not until:
        return until
    u = dict(until)
    if u["kind"] == "merged":
        merged, info = _is_merged(root, u["arg"])
        u["tip_at_start"] = info if merged is not None and len(str(info)) == 40 else None
        u["merged_at_start"] = bool(merged)
    elif u["kind"] == "tag":
        u["tags_at_start"] = (git(root, "tag", "-l", u["arg"]) or "").split()
    return u


def check(until: dict | None, root: str) -> tuple:
    """-> ("met" | "not_met" | "unknown", reason)"""
    if not until:
        return "not_met", "no end condition"
    kind, arg = until.get("kind"), until.get("arg", "")
    if kind == "text":
        return "unknown", "end condition '%s' can't be checked automatically" % arg
    if kind == "date":
        return ("met", "date %s reached" % arg) if today() >= arg else ("not_met", "before %s" % arg)
    if kind in ("exists", "gone"):
        present = os.path.exists(os.path.join(root, arg))
        if kind == "exists":
            return ("met", "`%s` now exists" % arg) if present else ("not_met", "`%s` does not exist yet" % arg)
        return ("met", "`%s` was removed" % arg) if not present else ("not_met", "`%s` still exists" % arg)
    if kind == "contains":
        if ":" not in arg:
            return "unknown", "bad contains: condition"
        path, text = arg.split(":", 1)
        try:
            with open(os.path.join(root, path), encoding="utf-8", errors="ignore") as fh:
                body = fh.read()
        except OSError:
            return "not_met", "`%s` not found" % path
        return ("met", "`%s` now mentions %s" % (path, text)) if text.lower() in body.lower() else ("not_met", "not mentioned yet")
    if kind == "tag":
        tags = (git(root, "tag", "-l", arg) or "").split()
        before = set(until.get("tags_at_start") or [])
        new = [t for t in tags if t not in before]
        if new:
            return "met", "release tag `%s` exists" % new[0]
        if tags is None:
            return "unknown", "could not read git tags"
        return "not_met", "no tag matching `%s` yet" % arg
    if kind == "merged":
        merged, info = _is_merged(root, arg)
        if merged is None:
            return "unknown", info
        if not merged:
            return "not_met", "branch `%s` is not merged yet" % arg
        if until.get("merged_at_start") and until.get("tip_at_start") and info == until.get("tip_at_start"):
            return "not_met", "branch `%s` has no new commits since the rule was made" % arg
        return "met", "branch `%s` is merged into %s" % (arg, default_branch(root))
    return "unknown", "unknown condition kind"


def glob_tags(pattern: str, tags: list) -> list:
    return [t for t in tags if fnmatch.fnmatch(t, pattern)]
