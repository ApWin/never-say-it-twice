"""Precise matching of commands and paths, so a block hits only what it is meant to.

Commands are split into simple commands on && || ; | & and newlines (outside quotes). Leading
environment assignments and wrappers (sudo, env, time, nohup, command, exec) are dropped. A pattern
matches when its leading words match the command's leading words (shell globs allowed per word) and
every flag in the pattern appears somewhere in the command.

Paths are resolved against the command's working folder and the project root before glob matching.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shlex

_WRAPPERS = {"sudo", "env", "time", "nohup", "command", "exec", "builtin"}
_SEPARATORS = {"&&", "||", ";", "|", "&", "|&", ";;", "\n", "(", ")"}
_MUTATING = {"rm", "mv", "cp", "touch", "truncate", "tee", "chmod", "chown", "ln", "unlink", "rmdir", "mkdir"}


def tokenize(cmd: str) -> list:
    lex = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return list(lex)
    except ValueError:  # unbalanced quotes: fall back to a plain split
        return cmd.split()


_FD_DUP = re.compile(r"\s*\d*>&\s*\d+")
_REDIRECT = re.compile(r"\s*\d*(?:>>?|<|&>)\s*(?:\"[^\"]*\"|'[^']*'|[^\s;&|()]+)")


def strip_redirects(cmd: str) -> str:
    """`pnpm test 2>&1 > out.txt` -> `pnpm test`: redirections don't change which command runs."""
    return _REDIRECT.sub(" ", _FD_DUP.sub(" ", cmd))


def simple_commands(cmd: str) -> list:
    out, cur = [], []
    for tok in tokenize(strip_redirects(cmd)):
        if tok in _SEPARATORS:
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        out.append(cur)
    cleaned = []
    for toks in out:
        i = 0
        while i < len(toks) and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[i]) or toks[i] in _WRAPPERS):
            i += 1
        if toks[i:]:
            cleaned.append(toks[i:])
    return cleaned


def _split_pattern(pattern: str) -> tuple:
    toks = shlex.split(pattern)
    head = []
    for t in toks:
        if t.startswith("-"):
            break
        head.append(t)
    flags = [t for t in toks[len(head):] if t.startswith("-")]
    rest = [t for t in toks[len(head):] if not t.startswith("-")]
    return head, flags, rest


def command_matches(pattern: str, cmd: str) -> bool:
    try:
        head, flags, rest = _split_pattern(pattern)
    except ValueError:
        return False
    if not head:
        return False
    for toks in simple_commands(cmd):
        base = [os.path.basename(toks[0])] + toks[1:]
        if len(base) < len(head):
            continue
        if not all(fnmatch.fnmatchcase(t, h) for t, h in zip(base, head)):
            continue
        tail = base[len(head):]
        if all(any(fnmatch.fnmatchcase(t, f) or t.startswith(f + "=") for t in tail) for f in flags) and \
                all(any(fnmatch.fnmatchcase(t, r) for t in tail) for r in rest):
            return True
    return False


def before_pipe(cmd: str) -> str:
    """The command whose output is being piped: `pnpm test 2>&1 | tail -40` -> `pnpm test`."""
    cmds = simple_commands(cmd.split("|", 1)[0]) if "|" in cmd else simple_commands(cmd)
    return " ".join(shlex.quote(t) if " " in t else t for t in (cmds[-1] if cmds else []))


def head_of(cmd: str, max_words: int = 3) -> str:
    """The identifying words of the first simple command: `npm test -- --watch` -> `npm test`."""
    cmds = simple_commands(cmd)
    if not cmds:
        return cmd.strip()
    words = []
    for t in cmds[0]:
        if t.startswith("-") or "/" in t and len(words) >= 1 or len(words) >= max_words:
            break
        words.append(os.path.basename(t) if not words else t)
    return " ".join(words) or cmds[0][0]


# ---------- paths ----------

def _glob_to_regex(pattern: str) -> re.Pattern:
    pattern = pattern.strip()
    while pattern.startswith("./"):
        pattern = pattern[2:]
    anchored = pattern.startswith("/")
    pattern = pattern.lstrip("/")
    # brace expansion {a,b}
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
            continue
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "{":
            j = pattern.find("}", i)
            if j > i:
                out += "(?:" + "|".join(re.escape(p) for p in pattern[i + 1:j].split(",")) + ")"
                i = j + 1
                continue
            out += re.escape(c)
        else:
            out += re.escape(c)
        i += 1
    prefix = "^" if anchored or "/" in pattern else "^(?:.*/)?"
    # a bare directory name also covers everything under it
    return re.compile(prefix + out + "(?:/.*)?$")


def rel_to_root(path: str, root: str, cwd: str | None = None) -> str | None:
    if not path:
        return None
    p = os.path.expanduser(path)
    if not os.path.isabs(p):
        p = os.path.join(cwd or root, p)
    p = os.path.normpath(p)
    real_root = os.path.realpath(root)
    for candidate in (p, os.path.realpath(p)):
        rel = os.path.relpath(candidate, real_root if candidate != p else root)
        if not rel.startswith(".."):
            return rel.replace(os.sep, "/")
    return None


def path_matches(globs: list, path: str, root: str, cwd: str | None = None) -> bool:
    rel = rel_to_root(path, root, cwd)
    if rel is None:
        return False
    return any(_glob_to_regex(g).match(rel) for g in globs or [])


def bash_write_targets(cmd: str) -> list:
    """Paths a shell command would change: rm/mv/cp/tee/... arguments, `sed -i` files, > redirects."""
    targets = []
    toks = tokenize(cmd)
    for i, t in enumerate(toks):
        if t in (">", ">>") and i + 1 < len(toks):
            targets.append(toks[i + 1])
    for sc in simple_commands(cmd):
        verb = os.path.basename(sc[0])
        args = [a for a in sc[1:] if not a.startswith("-")]
        if verb in _MUTATING:
            targets.extend(args)
        elif verb in ("sed", "perl") and any(a.startswith("-i") or a == "-pi" for a in sc[1:]):
            targets.extend(args[1:])
        elif verb == "git" and len(sc) > 1 and sc[1] in ("rm", "mv", "checkout", "restore"):
            targets.extend(a for a in args[1:] if a not in ("HEAD", "--"))
    return targets
