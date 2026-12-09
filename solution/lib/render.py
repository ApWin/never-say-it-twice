"""Generate the instruction files from the ledger.

Only plugin-owned content is ever written:
- the managed block in the root CLAUDE.md (project-wide rules),
- .claude/rules/nsit-*.md files (rules scoped to paths, with `paths:` front matter),
- lines tagged [nsit:r-0000] that replaced a hand-written line in place,
- .claude/nsit/DECISIONS.md (the full human-readable record, not loaded into context).

Rendering is a pure function of the ledger, so running it again after an interrupted write repairs
any mismatch. Files are only written when their content changes.
"""
from __future__ import annotations

import os
import re

import conditions
from scan import BLOCK_BEGIN, BLOCK_END, OWN_MARK, RULE_TAG, is_owned_file, read_lines
from scrub import scrub
from store import LIVE, atomic_write, nsit_dir, project_root


def _root_of(path: str) -> str:
    return project_root(os.path.dirname(path))

RULES_PREFIX = "nsit-"
SPEAKER_NOT_STATED = "speaker not stated"


def _date(r: dict) -> str:
    return (r.get("when") or "")[:10]


def source_phrase(r: dict) -> str:
    ev = r.get("evidence")
    if ev == "explicit":
        if (r.get("who") or SPEAKER_NOT_STATED) == SPEAKER_NOT_STATED:
            return "said in chat, speaker not stated, %s" % _date(r)
        return "%s in chat, %s" % (r.get("who"), _date(r))
    if ev == "observed":
        return "learned from a failed command, %s" % _date(r)
    if ev == "doc":
        return "written in %s" % ((r.get("source") or {}).get("ref") or "an instruction file")
    return "inferred by Claude, not confirmed, %s" % _date(r)


def scope_phrase(r: dict) -> str:
    sc = r.get("scope") or {}
    parts = []
    if sc.get("paths"):
        parts.append("files " + ", ".join("`%s`" % p for p in sc["paths"]))
    if sc.get("commands"):
        parts.append("running " + ", ".join("`%s`" % c for c in sc["commands"]))
    if sc.get("tasks"):
        parts.append("tasks about " + ", ".join(sc["tasks"]))
    return "; ".join(parts) or "the whole project"


def rule_line(r: dict) -> str:
    text = r.get("text", "").strip()
    if text and text[-1] not in ".!?":
        text += "."
    why = (r.get("why") or "not stated").strip().rstrip(".")
    meta = [source_phrase(r)]
    if r.get("until"):
        meta.append(conditions.describe(r["until"]))
    if r.get("status") == "unresolved":
        meta.append("unresolved: " + (r.get("unresolved_reason") or "needs checking"))
    chk = r.get("check") or {}
    if r.get("enforcement") == "block" and (chk.get("commands") or chk.get("paths")):
        what = ["`%s`" % c for c in chk.get("commands") or []] + ["edits to `%s`" % p for p in chk.get("paths") or []]
        meta.append("enforced: hook blocks " + ", ".join(what))
    return "- %s Why: %s. (%s) [nsit:%s]" % (text, why, "; ".join(meta), r["id"])


def _rendered_here(r: dict) -> bool:
    """A rule in conflict with a stronger one waits for the person: it is listed in DECISIONS.md, not given to
    Claude as an instruction next to the rule it contradicts."""
    return r.get("status") in LIVE and r.get("evidence") != "doc" and not r.get("placement") \
        and not r.get("conflicts_with")


def project_wide(led: dict) -> list:
    out = []
    for r in led["rules"]:
        sc = r.get("scope") or {}
        if _rendered_here(r) and not sc.get("paths") and not sc.get("commands") and not sc.get("tasks"):
            out.append(r)
    return out


def path_groups(led: dict) -> dict:
    groups: dict = {}
    for r in led["rules"]:
        sc = r.get("scope") or {}
        if _rendered_here(r) and sc.get("paths"):
            groups.setdefault(tuple(sc["paths"]), []).append(r)
    return groups


def _slug(s: str) -> str:
    s = re.sub(r"[*{}?\[\]]", "", s)
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()
    return s[:40] or "rules"


def _digest(lines: list) -> str:
    from store import short_hash

    return short_hash("\n".join(lines), n=8)


def _write_if_changed(path: str, text: str, scrub_all: bool = True) -> bool:
    """scrub_all=False for a file that also holds the person's text: then only the generated lines (already scrubbed
    by the caller) are touched, and their own words are never rewritten."""
    if scrub_all:
        text = scrub(text, _root_of(path))
    try:
        with open(path, encoding="utf-8") as fh:
            if fh.read() == text:
                return False
    except OSError:
        pass
    atomic_write(path, text)
    return True


def _render_claude_md(root: str, led: dict) -> None:
    path = os.path.join(root, "CLAUDE.md")
    rules = project_wide(led)
    lines = read_lines(root, "CLAUDE.md") if os.path.exists(path) else []
    # strip any existing managed block
    out, in_block, had_block = [], False, False
    for line in lines:
        s = line.strip()
        if s.startswith(BLOCK_BEGIN):
            in_block = had_block = True
            continue
        if in_block:
            if s.startswith(BLOCK_END):
                in_block = False
            continue
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    if not rules and not had_block:
        return
    if rules:
        body = [scrub(rule_line(r), root) for r in rules]
        block = [
            "%s rules=%s: written from .claude/nsit/ledger.json; change rules with `nsit`, not by hand -->"
            % (BLOCK_BEGIN, _digest(body)),
            "## Rules kept by never-say-it-twice (whole project)",
            "",
        ] + body + [BLOCK_END]
        if out:
            out.append("")
        out.extend(block)
    text = "\n".join(out).rstrip("\n") + "\n" if out else ""
    if not text.strip():
        if os.path.exists(path) and had_block:
            os.remove(path)
        return
    if os.path.exists(path) or rules:
        _write_if_changed(path, text, scrub_all=False)


def _render_rule_files(root: str, led: dict) -> None:
    rdir = os.path.join(root, ".claude", "rules")
    wanted = {}
    for globs, rules in sorted(path_groups(led).items()):
        name = RULES_PREFIX + _slug(globs[0]) + ".md"
        if name in wanted or _taken_by_person(root, name):
            name = RULES_PREFIX + _slug(globs[0]) + "-" + rules[0]["id"] + ".md"
        n = 2
        while name in wanted or _taken_by_person(root, name):
            name = RULES_PREFIX + _slug(globs[0]) + "-%s-%d.md" % (rules[0]["id"], n)
            n += 1
        lines = [rule_line(r) for r in rules]
        body = ["---", "paths:"] + ['  - "%s"' % g for g in globs] + ["---"]
        body += [
            "%s rules=%s: written from .claude/nsit/ledger.json; change rules with `nsit`, not by hand -->"
            % (OWN_MARK, _digest(lines)),
            "# Rules for %s" % ", ".join("`%s`" % g for g in globs),
            "",
        ] + lines
        wanted[name] = "\n".join(body) + "\n"
    if wanted:
        os.makedirs(rdir, exist_ok=True)
    for name, text in wanted.items():
        _write_if_changed(os.path.join(rdir, name), text)
    if os.path.isdir(rdir):
        for name in os.listdir(rdir):
            rel = os.path.join(".claude", "rules", name)
            if name.startswith(RULES_PREFIX) and name.endswith(".md") and name not in wanted and is_owned_file(root, rel):
                os.remove(os.path.join(rdir, name))


def _taken_by_person(root: str, name: str) -> bool:
    rel = os.path.join(".claude", "rules", name)
    return os.path.exists(os.path.join(root, rel)) and not is_owned_file(root, rel)


def _render_in_place(root: str, led: dict) -> None:
    """Lines that replaced a hand-written line keep their place; they follow their rule's status."""
    by_id = {r["id"]: r for r in led["rules"]}
    files = {r["placement"]["file"] for r in led["rules"] if r.get("placement")}
    for rel in files:
        lines = read_lines(root, rel)
        if not lines:
            continue
        out, changed = [], False
        for line in lines:
            m = RULE_TAG.search(line)
            r = by_id.get(m.group(1)) if m else None
            if r and r.get("placement"):
                if r.get("status") in LIVE:
                    indent = re.match(r"^(\s*)", line).group(1)
                    new = indent + scrub(rule_line(r), root)
                    changed |= new != line
                    out.append(new)
                else:
                    changed = True  # ended: the line goes
                continue
            out.append(line)
        if changed:
            atomic_write(os.path.join(root, rel), "\n".join(out))  # the person's lines are left exactly as they are


def decisions_md(led: dict) -> str:
    order = {"active": 0, "unresolved": 1, "candidate": 2, "expired": 3, "superseded": 4}
    rules = sorted(led["rules"], key=lambda r: (order.get(r.get("status"), 9), r["id"]))
    out = [
        "# Decisions kept by never-say-it-twice",
        "",
        "Written from `ledger.json` (generation %d). Every rule this project has kept, with who said it, when, why, "
        "where it applies, what ends it, and what replaced it. Not loaded into Claude's context." % led["generation"],
        "",
    ]
    for r in rules:
        chk = r.get("check") or {}
        counts = r.get("counts") or {}
        out.append("## %s · %s · %s" % (r["id"], r.get("status", "?"), r.get("text", "")))
        out.append("- **Why:** %s" % (r.get("why") or "not stated"))
        out.append("- **Who, when:** %s, %s%s" % (r.get("who") or "unknown", r.get("when", ""),
                                                  " (at commit %s)" % r["commit"] if r.get("commit") else ""))
        src = r.get("source") or {}
        q = ' — "%s"' % r["quote"] if r.get("quote") else ""
        out.append("- **Source:** %s (%s)%s" % (src.get("kind", "?"), r.get("evidence", "?"), q))
        if src.get("ref"):
            out.append("- **Evidence:** %s" % src["ref"])
        out.append("- **Applies to:** %s" % scope_phrase(r))
        if r.get("until"):
            out.append("- **Ends:** %s" % conditions.describe(r["until"]))
        enf = r.get("enforcement", "remind")
        what = [c for c in chk.get("commands") or []] + ["edits to " + p for p in chk.get("paths") or []]
        if what:
            out.append("- **Enforcement:** %s %s (violations %d, blocked %d)" % (
                "blocks" if enf == "block" else "watches", ", ".join("`%s`" % w for w in what),
                counts.get("violations", 0), counts.get("blocked", 0)))
        else:
            out.append("- **Enforcement:** reminder")
        if r.get("status") == "unresolved":
            out.append("- **Unresolved:** %s%s" % (r.get("unresolved_reason") or "needs checking",
                                                   " (not given to Claude as an instruction until the person decides)"
                                                   if r.get("conflicts_with") else ""))
        if r.get("candidate_reason"):
            out.append("- **Why not promoted:** %s" % r["candidate_reason"])
        hist = []
        if r.get("supersedes"):
            hist.append("replaces " + ", ".join(r["supersedes"]))
        if r.get("superseded_by"):
            hist.append("replaced by " + r["superseded_by"])
        if r.get("ended"):
            hist.append("ended %s: %s" % (r["ended"].get("at", ""), r["ended"].get("reason", "")))
        for h in r.get("history") or []:
            hist.append(h)
        if hist:
            out.append("- **History:** " + "; ".join(hist))
        out.append("")
    return "\n".join(out)


def ensure_rendered(root: str, led: dict) -> None:
    _render_claude_md(root, led)
    _render_rule_files(root, led)
    _render_in_place(root, led)
    if led["rules"]:
        _write_if_changed(os.path.join(nsit_dir(root), "DECISIONS.md"), decisions_md(led))
