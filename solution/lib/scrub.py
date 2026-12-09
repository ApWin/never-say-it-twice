"""One scrubber for every string the plugin writes to disk.

Nothing reaches the ledger, the runtime files or a generated instruction file without passing through
scrub(). It removes known key formats, secret-looking assignments, passwords in URLs, bearer tokens,
JWTs, private keys, long random strings, and any literal value found in the project's .env files.
"""
from __future__ import annotations

import math
import os
import re

REDACTED = "[REDACTED]"

_KNOWN = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bnpm_[A-Za-z0-9]{30,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    re.compile(r"\b[rs]k_(?:live|test)_[0-9A-Za-z]{16,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
]
# NAME=value / NAME: value where the name says it is secret.
_ASSIGN = re.compile(
    r"(?i)\b([A-Z0-9_.-]*(?:secret|token|passw(?:or)?d|pwd|api[_-]?key|access[_-]?key|private[_-]?key|"
    r"client[_-]?secret|credential|auth[_-]?key|session[_-]?key|signing[_-]?key)[A-Z0-9_.-]*)"
    r"(\s*[:=]\s*)([\"']?)([^\s\"'&;,]{3,})\3"
)
# --password value, --token=value
_FLAG = re.compile(r"(?i)(--?(?:password|passwd|pass|token|api-key|apikey|secret|key)[ =])([\"']?)([^\s\"']{3,})\2")
_URL_CRED = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")
_BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{12,}")
_AUTH_HEADER = re.compile(r"(?i)(authorization|x-api-key|api-key|x-auth-token)(\s*[:=]\s*)([\"']?)[^\s\"']+(?:\s+[^\s\"']+)?\3")
_LONG = re.compile(r"[A-Za-z0-9_+=/-]{32,}")
_WORDY = re.compile(r"^[A-Za-z]+(?:[_-][A-Za-z0-9]{1,14})*$")

# .env values that are plainly not secrets and would otherwise wreck ordinary rule text.
_HARMLESS = {
    "true", "false", "development", "production", "staging", "localhost", "test", "testing", "debug",
    "info", "warning", "error", "enabled", "disabled", "local", "default", "none", "null",
}

_env_cache: dict = {}


def _entropy(s: str) -> float:
    counts: dict = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _looks_random(tok: str) -> bool:
    if _WORDY.match(tok):
        return False  # SOME_LONG_CONSTANT_NAME or kebab-case words
    if re.fullmatch(r"[0-9a-f]{40}", tok):
        return False  # a git commit id
    has_digit = bool(re.search(r"\d", tok))
    has_alpha = bool(re.search(r"[A-Za-z]", tok))
    return has_digit and has_alpha and _entropy(tok) >= 3.5


def _redact_long(m) -> str:
    tok = m.group(0)
    if "/" in tok and (tok.startswith(("/", ".", "~")) or tok.count("/") >= 2):
        # a path: only random-looking segments go
        return "/".join(REDACTED if len(seg) >= 20 and _looks_random(seg) else seg for seg in tok.split("/"))
    return REDACTED if _looks_random(tok) else tok


def env_values(root: str | None) -> list:
    """Literal values from the project's .env files (never .env.example and friends)."""
    if not root:
        return []
    if root in _env_cache:
        return _env_cache[root]
    values = set()
    skip_dirs = {".git", "node_modules", "vendor", "dist", "build", ".venv", "venv", "__pycache__"}
    base_depth = root.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        if dirpath.count(os.sep) - base_depth >= 3:
            dirnames[:] = []
        for name in filenames:
            if not (name == ".env" or name.startswith(".env.") or name.endswith(".env")):
                continue
            if re.search(r"\.(example|sample|template|dist)$", name):
                continue
            try:
                with open(os.path.join(dirpath, name), encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        val = line.split("=", 1)[1].strip().strip("'\"")
                        if len(val) < 6 or val.lower() in _HARMLESS:
                            continue
                        if re.fullmatch(r"\d{1,7}", val):
                            continue
                        values.add(val)
            except OSError:
                continue
    out = sorted(values, key=len, reverse=True)
    _env_cache[root] = out
    return out


def scrub(text, root: str | None = None):
    if not isinstance(text, str) or not text:
        return text
    s = text
    for val in env_values(root):
        if val in s:
            s = s.replace(val, REDACTED)
    for pat in _KNOWN:
        s = pat.sub(REDACTED, s)
    s = _URL_CRED.sub(lambda m: m.group(1) + m.group(2) + ":" + REDACTED + "@", s)
    s = _AUTH_HEADER.sub(lambda m: m.group(1) + m.group(2) + REDACTED, s)
    s = _BEARER.sub(lambda m: m.group(1) + " " + REDACTED, s)
    s = _ASSIGN.sub(lambda m: m.group(1) + m.group(2) + REDACTED, s)
    s = _FLAG.sub(lambda m: m.group(1) + REDACTED, s)
    s = _LONG.sub(_redact_long, s)
    return s


def scrub_obj(obj, root: str | None = None):
    """Scrub every string inside a JSON-like structure."""
    if isinstance(obj, str):
        return scrub(obj, root)
    if isinstance(obj, list):
        return [scrub_obj(x, root) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub_obj(v, root) for k, v in obj.items()}
    return obj
