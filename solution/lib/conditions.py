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


def _first_parents(root: str, base: str, limit: int = 5000) -> set:
    return set((git(root, "rev-list", "--first-parent", "-n", str(limit), base) or "").split())


def _merge_commit_for(root: str, branch: str, base: str, since: str | None) -> str | None:
    """A merge commit on the default branch that names exactly this branch (not one that merely contains its name)."""
    rng = "%s..%s" % (since, base) if since else base
    log = git(root, "log", rng, "--merges", "-n", "500", "--format=%h%x09%s") or ""
    b = re.escape(branch)
    exact = re.compile(r"^Merge (?:remote-tracking )?branch '(?:origin/)?%s'(?: into \S+)?$|"
                       r"^Merge pull request #\d+ from [^/\s]+/%s$|^Merge branch '%s' of \S+$" % (b, b, b))
    for line in log.split("\n"):
        if "\t" in line:
            h, subj = line.split("\t", 1)
            if exact.match(subj.strip()):
                return h
    return None


def _is_merged(root: str, branch: str, base_at_start: str | None = None) -> tuple:
    """-> (True | False | None, info). Merged means work from the branch landed on the default branch after the
    rule was made: its tip is on the default branch, wasn't there when the rule was made, and wasn't committed on the
    default branch itself (a branch created or reset to main has no work of its own). A merge commit naming exactly
    this branch also counts. Fast-forward and squash merges can't be told apart from ordinary commits; such a rule
    stays in force until the person ends it."""
    base = default_branch(root)
    if not base:
        return None, "no default branch"
    if branch == base:
        return None, "the branch is the default branch"
    tip = _branch_tip(root, branch)
    if tip:
        on_base = git(root, "merge-base", "--is-ancestor", tip, base) is not None
        if not on_base:
            return False, tip
        if base_at_start and git(root, "merge-base", "--is-ancestor", tip, base_at_start) is not None:
            return False, "branch `%s` has no work that wasn't already on %s" % (branch, base)
        if tip in _first_parents(root, base):
            found = _merge_commit_for(root, branch, base, base_at_start)
            if found:
                return True, "merge commit " + found
            return False, "branch `%s` points at a commit made on %s, not at merged work" % (branch, base)
        return True, tip
    found = _merge_commit_for(root, branch, base, base_at_start)
    if found:
        return True, "merge commit " + found
    return None, "branch `%s` not found and no merge commit names it" % branch


def snapshot(until: dict | None, root: str) -> dict | None:
    """Record the state at the moment the rule is made, so only work merged after it can end the rule."""
    if not until:
        return until
    u = dict(until)
    if u["kind"] == "merged":
        base = default_branch(root)
        u["base_at_start"] = git(root, "rev-parse", base) if base else None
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
        merged, info = _is_merged(root, arg, until.get("base_at_start"))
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
