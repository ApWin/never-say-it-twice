"""One scrubber for every string the plugin writes to disk.

Nothing reaches the ledger, the runtime files or a generated instruction file without passing through
scrub(). It removes known key formats, secret-looking assignments (NAME=value, --flag value, "the pin is
1234"), passwords in URLs, bearer tokens, JWTs, private keys, long random strings, and any literal value found
in the project's .env files: every value of a secret-named variable (PIN, PASSWORD, TOKEN, KEY, ...), however
short, and every other value of 6 characters or more.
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
_FLAG = re.compile(r"(?i)(--?(?:password|passwd|pass|passcode|pin|otp|token|api-key|apikey|secret|key)[ =])([\"']?)([^\s\"']{3,})\2")
# NAME=value where one part of the name is PIN, OTP, ... (SERVICE_PIN=4821, db.passcode: 1234)
_SHORT_SECRET_ASSIGN = re.compile(
    r"(?i)\b((?:[A-Z0-9]+[_.-])*(?:pin|pincode|passcode|otp|cvv|cvc|ssn)(?:[_.-][A-Z0-9]+)*)(\s*[:=]\s*)([\"']?)([^\s\"'&;,]{3,})\3")
# prose: "the password is hunter22", "pin: 4821", "otp 993311"
_PROSE = re.compile(
    r"(?i)\b(password|passwd|passphrase|passcode|pin(?:\s*code)?|otp|one[- ]time (?:code|password)|security code|"
    r"verification code|secret|token|api[ _-]?key|access[ _-]?key|private[ _-]?key|cvv|cvc)"
    r"((?:\s+(?:is|was|=|:))+\s+|\s*[:=#]\s*|\s+)([\"']?)([^\s\"',;]{3,})\3")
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


_SECRET_NAME = re.compile(r"(?i)(secret|token|passw|passwd|pwd|pass\b|passcode|pin|otp|key|auth|cred|private|salt|"
                          r"cookie|session|signature|cert|dsn|conn|webhook|account|iban|card|cvv|cvc|ssn|license)")


def _prose_value(m) -> str:
    val = m.group(4)
    word = m.group(1).lower()
    short_kind = word.startswith(("pin", "otp", "cvv", "cvc", "passcode", "security", "verification", "one"))
    if short_kind and re.search(r"\d", val):
        return m.group(1) + m.group(2) + m.group(3) + REDACTED + m.group(3)
    if not m.group(2).strip() and not re.search(r"\d", val):
        return m.group(0)  # "secret management", "api key rotation": ordinary words
    if re.search(r"\d", val) or len(val) >= 8:
        # "the password is hunter22" / "token abcdefgh..."; plain words like "required" are left alone
        if val.lower() in ("required", "missing", "invalid", "expired", "incorrect", "optional", "needed",
                           "rejected", "wrong", "correct", "provided", "configured", "unchanged", "redacted"):
            return m.group(0)
        if val.startswith("[") or val.startswith("<") or val.startswith("$"):
            return m.group(0)
        return m.group(1) + m.group(2) + m.group(3) + REDACTED + m.group(3)
    return m.group(0)


def env_values(root: str | None) -> list:
    """Literal values from the project's .env files (never .env.example and friends), longest first.
    A secret-named variable (SERVICE_PIN, DB_PASSWORD, API_TOKEN, ...) gives its value however short it is."""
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
                        name, val = line.split("=", 1)
                        name = name.replace("export ", "").strip()
                        val = val.strip().strip("'\"")
                        if not val or val.lower() in _HARMLESS:
                            continue
                        if _SECRET_NAME.search(name):
                            if len(val) >= 3:
                                values.add(val)
                            continue
                        if len(val) < 6 or re.fullmatch(r"\d{1,5}", val):
                            continue  # ports, timeouts, short flags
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
        if val not in s:
            continue
        if len(val) < 8 and re.fullmatch(r"[A-Za-z0-9]+", val):
            # short values: whole tokens only, so a PIN of 4821 doesn't eat part of 148210 or a hash
            s = re.sub(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(val), REDACTED, s)
        else:
            s = s.replace(val, REDACTED)
    for pat in _KNOWN:
        s = pat.sub(REDACTED, s)
    s = _URL_CRED.sub(lambda m: m.group(1) + m.group(2) + ":" + REDACTED + "@", s)
    s = _AUTH_HEADER.sub(lambda m: m.group(1) + m.group(2) + REDACTED, s)
    s = _BEARER.sub(lambda m: m.group(1) + " " + REDACTED, s)
    s = _ASSIGN.sub(lambda m: m.group(1) + m.group(2) + REDACTED, s)
    s = _SHORT_SECRET_ASSIGN.sub(lambda m: m.group(1) + m.group(2) + REDACTED, s)
    s = _FLAG.sub(lambda m: m.group(1) + REDACTED, s)
    s = _PROSE.sub(_prose_value, s)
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
