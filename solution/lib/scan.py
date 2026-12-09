"""Reading the project's instruction files: staleness, hand-written prohibitions, and related lines.

Staleness follows Mehtiyev et al. (arXiv 2611.09802): take the paths named in inline code, check they
still exist, and flag only paths that git shows once existed. A moved path is looked up in git's rename
history so the line can be corrected rather than deleted. Commands are checked too: `npm run x`,
`pnpm x`, `yarn x` need a package.json script, `make x` needs a Makefile target.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter

from store import git

OWN_MARK = "<!-- never-say-it-twice:owned"
BLOCK_BEGIN = "<!-- never-say-it-twice:begin"
BLOCK_END = "<!-- never-say-it-twice:end -->"
RULE_TAG = re.compile(r"\[nsit:(r-\d{4})\]")

_SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", ".venv", "venv", "__pycache__", ".next", "target"}
_FILE_EXT = r"(?:py|js|mjs|cjs|ts|tsx|jsx|json|md|mdx|yml|yaml|toml|sh|go|rs|rb|java|kt|swift|css|scss|html|sql|lock|txt|cfg|ini|env|vue|svelte|php|cs|c|h|cpp)"
_PATHLIKE = re.compile(r"^(?:\./)?[\w@.+-]+(?:/[\w@.+-]+)+/?$|^[\w@+-]+\." + _FILE_EXT + "$")


def instruction_files(root: str) -> list:
    """Hand-written and generated instruction files Claude Code loads, relative to root."""
    found = []
    for name in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", os.path.join(".claude", "CLAUDE.md")):
        if os.path.isfile(os.path.join(root, name)):
            found.append(name)
    rules_dir = os.path.join(root, ".claude", "rules")
    for dirpath, _dirs, files in os.walk(rules_dir):
        for f in sorted(files):
            if f.endswith(".md"):
                found.append(os.path.relpath(os.path.join(dirpath, f), root))
    base = root.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
        if dirpath.count(os.sep) - base >= 4:
            dirnames[:] = []
        if dirpath == root:
            continue
        for f in ("CLAUDE.md", "CLAUDE.local.md"):
            if f in files:
                found.append(os.path.relpath(os.path.join(dirpath, f), root))
    return [p.replace(os.sep, "/") for p in found]


def read_lines(root: str, rel: str) -> list:
    try:
        with open(os.path.join(root, rel), encoding="utf-8", errors="ignore") as fh:
            return fh.read().split("\n")
    except OSError:
        return []


def is_owned_file(root: str, rel: str) -> bool:
    if os.path.basename(rel).startswith("nsit-"):
        return True
    head = "\n".join(read_lines(root, rel)[:8])
    return OWN_MARK in head


def hand_written_lines(root: str):
    """Yield (file, line_no, text) for lines the person wrote: not in generated files,
    not inside the managed block, not carrying a rule tag, not inside fenced code."""
    for rel in instruction_files(root):
        if is_owned_file(root, rel):
            continue
        in_block = in_fence = False
        for i, line in enumerate(read_lines(root, rel), 1):
            s = line.strip()
            if s.startswith(BLOCK_BEGIN):
                in_block = True
                continue
            if s.startswith(BLOCK_END):
                in_block = False
                continue
            if s.startswith("```"):
                in_fence = not in_fence
                continue
            if in_block or in_fence or RULE_TAG.search(line) or not s:
                continue
            yield rel, i, line


def code_spans(line: str) -> list:
    return re.findall(r"`([^`\n]+)`", line)


# ---------- staleness ----------

def _existed_in_git(root: str, rel: str) -> bool:
    return bool(git(root, "log", "--all", "-n", "1", "--format=%h", "--", rel))


def find_move(root: str, rel: str) -> tuple:
    """-> (new_path or None, commit or None). Handles moved files and moved folders."""
    rel = rel.rstrip("/")
    out = git(root, "log", "-M", "--diff-filter=RD", "--name-status", "--format=@%h", "-n", "300", timeout=8.0)
    if not out:
        return None, None
    commit, targets = None, Counter()
    first_commit = {}
    deleted_in = None
    for line in out.split("\n"):
        if line.startswith("@"):
            commit = line[1:]
            continue
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith("R"):
            old, new = parts[1], parts[2]
            if old == rel:
                return new, commit
            if old.startswith(rel + "/"):
                suffix = old[len(rel):]
                if new.endswith(suffix):
                    nd = new[: -len(suffix)]
                    targets[nd] += 1
                    first_commit.setdefault(nd, commit)
        elif len(parts) == 2 and parts[0] == "D" and (parts[1] == rel or parts[1].startswith(rel + "/")):
            deleted_in = deleted_in or commit
    if targets:
        nd, _ = targets.most_common(1)[0]
        return nd, first_commit[nd]
    return None, deleted_in


def _package_scripts(root: str, base_dir: str) -> dict | None:
    for d in (base_dir, root):
        p = os.path.join(d, "package.json")
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as fh:
                    return (json.load(fh) or {}).get("scripts") or {}
            except (OSError, ValueError):
                return None
    return None


def _make_targets(root: str, base_dir: str) -> set | None:
    for d in (base_dir, root):
        for name in ("Makefile", "makefile", "GNUmakefile"):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8", errors="ignore") as fh:
                        return set(re.findall(r"^([A-Za-z0-9_.\-/]+)\s*:(?!=)", fh.read(), re.M))
                except OSError:
                    return None
    return None


_PM_BUILTINS = {"install", "i", "ci", "add", "remove", "rm", "exec", "dlx", "x", "init", "publish", "update", "up",
                "upgrade", "link", "unlink", "audit", "outdated", "list", "ls", "why", "create", "config", "login",
                "logout", "pack", "prune", "rebuild", "store", "version", "help", "env", "info", "dedupe", "import",
                "workspace", "workspaces", "cache", "global", "set", "node", "patch", "npx", "bin", "root", "uninstall"}


def _script_problem(span: str, root: str, base_dir: str) -> str | None:
    toks = span.split()
    if len(toks) < 2:
        return None
    pm = toks[0]
    if pm in ("npm", "pnpm", "yarn", "bun"):
        if toks[1] == "run" and len(toks) >= 3:
            script = toks[2]
        elif pm == "npm" and toks[1] in ("test", "start", "t"):
            script = "test" if toks[1] == "t" else toks[1]
        elif pm != "npm" and not toks[1].startswith("-") and toks[1] not in _PM_BUILTINS:
            script = toks[1]
        else:
            return None
        scripts = _package_scripts(root, base_dir)
        if scripts is not None and script not in scripts:
            return "package.json has no `%s` script" % script
        return None
    if pm == "make" and not toks[1].startswith("-"):
        targets = _make_targets(root, base_dir)
        if targets is not None and toks[1] not in targets:
            return "the Makefile has no `%s` target" % toks[1]
    return None


def _path_tokens(span: str) -> list:
    out = []
    for t in span.split():
        t = t.strip("'\"(),;")
        if t.startswith(("-", "$", "~", "/", "http", "<")) or any(c in t for c in "*?{}[]=:"):
            continue
        if _PATHLIKE.match(t):
            out.append(t[2:] if t.startswith("./") else t)
    return out


def stale_items(root: str, files_lines=None) -> list:
    """Every stale reference in hand-written instruction lines, with a suggested correction."""
    items = []
    lines = files_lines if files_lines is not None else list(hand_written_lines(root))
    checked = {}
    for rel, n, text in lines:
        base_dir = os.path.join(root, os.path.dirname(rel))
        for span in code_spans(text):
            problem = _script_problem(span, root, base_dir)
            if problem:
                items.append({"file": rel, "line": n, "text": text.strip(), "ref": span, "kind": "command",
                              "problem": problem, "suggestion": None})
                continue
            for p in _path_tokens(span):
                if os.path.exists(os.path.join(root, p)) or os.path.exists(os.path.join(base_dir, p)):
                    continue
                key = p.rstrip("/")
                if key not in checked:
                    if not _existed_in_git(root, key):
                        checked[key] = None
                    else:
                        checked[key] = find_move(root, key)
                res = checked[key]
                if res is None:
                    continue
                new, commit = res
                if new:
                    problem = "`%s` moved to `%s`%s" % (key, new, " in " + commit if commit else "")
                else:
                    problem = "`%s` no longer exists%s" % (key, " (deleted in %s)" % commit if commit else "")
                items.append({"file": rel, "line": n, "text": text.strip(), "ref": key, "kind": "path",
                              "problem": problem, "suggestion": new})
    return items


# ---------- hand-written prohibitions ----------

_PROHIBIT = re.compile(
    r"(?i)\b(?:never|do not|don't|dont|must not|mustn't|should not|shouldn't|avoid|no longer)\s+(?:ever\s+)?"
    r"(?:run|use|call|execute|invoke|edit|modify|touch|change|commit to|push to|install with|install|start|deploy with)?"
    r"\s*(?:the\s+)?`([^`]+)`")
_INSTEAD = re.compile(r"(?i)(?:\buse\b|\brun\b|\bprefer\b).*?(?:,?\s+not|instead of|rather than)\s+`([^`]+)`")


def prohibitions_in(text: str) -> list:
    """Targets a hand-written line forbids: 'Never run `npm install`', 'Use `pnpm`, not `npm`'."""
    if re.search(r"(?i)\b(don't|do not)\s+forget\b", text):
        return []
    targets = [m.group(1).strip() for m in _PROHIBIT.finditer(text)]
    targets += [m.group(1).strip() for m in _INSTEAD.finditer(text)]
    seen, out = set(), []
    for t in targets:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def classify_target(target: str) -> str:
    t = target.strip()
    if " " not in t and ("/" in t or re.search(r"\." + _FILE_EXT + r"$", t)):
        return "path"
    return "command"


# ---------- lines related to a rule ----------

def related_lines(root: str, terms: list) -> list:
    """Hand-written lines that mention any of the terms in code spans (for conflict checks)."""
    terms = [t for t in terms if t and len(t) >= 2]
    if not terms:
        return []
    out = []
    for rel, n, text in hand_written_lines(root):
        spans = code_spans(text)
        hay = " ".join(spans).lower()
        words = set(re.findall(r"[\w./:@-]+", hay))
        for t in terms:
            tl = t.lower()
            if tl in words or (" " in tl and tl in hay) or any(s.lower().startswith(tl + " ") for s in spans):
                out.append({"file": rel, "line": n, "text": text.strip()})
                break
    return out
