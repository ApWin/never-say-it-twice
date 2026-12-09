"""One scrubber for every string the plugin writes to disk.

Nothing reaches the ledger, the runtime files or a generated instruction file without passing through
scrub(). The plugin also keeps as little as it can in the first place: command output is never stored,
and a session's prompts and commands are dropped when it ends (see engine.py and hooks.py).

What scrub() removes:
- known key and token formats (Anthropic, OpenAI, GitHub, GitLab, npm, AWS, Slack, Google, Stripe, ...), JWTs, private keys
- the value of anything whose name says secret: NAME=value, NAME: value, --flag value, `-u user:pass`, headers,
  passwords in URLs (with or without a user name), and the same in prose ("the staging password is tiger", "pw: x",
  "door code is 7731", "MFA code 482913")
- payment card numbers (Luhn-checked), US social security numbers, IBANs
- long random-looking strings
- literal values from the project's .env files: every value of a secret-named variable however short, and other
  values that look like data rather than words (so `DB_HOST=postgres` doesn't erase the word "postgres")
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
    re.compile(r"\bgl(?:pat|dt|rt|cbt|ptt|ft|imt|agent|oas|soat)-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bnpm_[A-Za-z0-9]{30,}"),
    re.compile(r"\bpypi-[A-Za-z0-9_-]{40,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{30,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprse]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    re.compile(r"\b[rsp]k_(?:live|test)_[0-9A-Za-z]{16,}"),
    re.compile(r"\bwhsec_[0-9A-Za-z]{20,}"),
    re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:shpat|shpss|shpca)_[0-9a-fA-F]{20,}"),
    re.compile(r"\bdop_v1_[0-9a-f]{40,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
]

# ---------- does a name or a noun mean "secret"? ----------

# Whole parts of a name (DB_PASS, db.pw, X-Session-Id) ...
_SECRET_PARTS = {
    "secret", "secrets", "token", "tokens", "pass", "password", "passwd", "passphrase", "pwd", "pw", "pin", "pincode",
    "passcode", "otp", "totp", "mfa", "2fa", "key", "keys", "apikey", "auth", "credential", "credentials", "cred", "creds",
    "private", "salt", "cookie", "session", "sid", "signature", "sig", "cert", "dsn", "webhook", "cvv", "cvc", "ssn",
    "iban", "card", "license", "licence", "bearer", "jwt", "hmac", "seed", "mnemonic", "pat", "login",
}
# ... or a word inside a name written without separators (DBPASSWORD, myApiKey).
_SECRET_INSIDE = ("password", "passwd", "passphrase", "passcode", "secret", "token", "apikey", "credential", "privatekey",
                  "accesskey", "authkey", "sessionkey", "signingkey", "clientsecret")


def secret_name(name: str) -> bool:
    n = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name or "")
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", n.lower()) if p]
    if any(p in _SECRET_PARTS for p in parts):
        return True
    flat = "".join(parts)
    return any(w in flat for w in _SECRET_INSIDE)


# NAME=value / NAME: value (also inside JSON/YAML and shell lines)
_ASSIGN = re.compile(r"(?<![\w.-])([A-Za-z_][A-Za-z0-9_.-]*)([\"']?\s*[:=]\s*)([\"']?)([^\s\"'&;,)]{3,})\3")
# --password value, --token=value, --pin 4821
_FLAG = re.compile(r"(?i)(?<![\w-])(--?(?:password|passwd|pass|passphrase|passcode|pin|otp|token|api-?key|access-key|"
                   r"secret|client-secret|key|auth|cookie|private-key)(?:\s+|=))([\"']?)([^\s\"']{3,})\2")
# -u user:pass, --user user:pass, --proxy-user u:p
_USER_PASS = re.compile(r"(?<![\w-])(-u|-U|--user|--proxy-user|--creds|--credentials)(\s*=?\s*)([\"']?)([^\s:\"']*):([^\s\"']+)\3")
# programs whose -p / -P takes a password: mysql -phunter22, docker login -p x, sshpass -p x, zip -P x
_PW_PROGRAMS = re.compile(r"(?i)\b(mysql|mysqldump|mysqladmin|mysqlimport|mysqlsh|mariadb|mariadb-dump|docker|podman|nerdctl|"
                          r"buildah|skopeo|sshpass|zip|7z|7za|unzip|unrar|rar|twine|helm|oc|sqlcmd|smbclient|ldapsearch)\b"
                          r"([^|;&\n]*)")
_SHORT_PW = re.compile(r"(?<![\w-])(-[pPw])(?:\s+|=)?([\"']?)([^\s\"'-][^\s\"']*)\2")
_URL_CRED = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s@]*)@")
_BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{12,}")
_AUTH_HEADER = re.compile(r"(?i)\b(authorization|proxy-authorization|x-api-key|api-key|x-auth-token|x-access-token|"
                          r"x-api-token|private-token|x-csrf-token|cookie|set-cookie|x-session-id)(\s*[:=]\s*)([\"']?)"
                          r"[^\"'\n]*?(?=\3(?:\s|$)|$|[\"']\s)")
# prose: "the password for staging is hunter22", "pw: x", "wifi pass is x", "db creds are a:b", "door code is 7731"
_NOUN = (r"(?:pass\s?phrase|password|passwd|passcode|pass|pwd|pw|pin(?:\s?code)?|otp|totp|one[- ]time (?:code|password)|"
         r"(?:2fa|mfa|sms|auth|login|access|door|gate|alarm|garage|safe|lock|unlock|security|verification|confirmation|backup|"
         r"recovery|entry|building|wifi|wi-fi|card)\s+(?:code|pin)|secret|token|creds|credentials|"
         r"(?:api|access|private|secret|vault|ssh|license|licence|encryption|master|signing|deploy|admin)[ _-]?key|cvv|cvc)")
_PROSE = re.compile(r"(?i)\b(" + _NOUN + r")((?:\s+(?:for|of|to|on|at)\s+(?:the\s+|our\s+|my\s+)?[\w.-]+)?"
                    r"(?:\s+(?:is|was|are|were|=|:|-)\s+|\s*[:=#]\s*|\s+))([\"']?)([^\s\"',;]{3,})\3")
_ORDINARY = {
    "required", "missing", "invalid", "expired", "incorrect", "optional", "needed", "rejected", "wrong", "correct",
    "provided", "configured", "unchanged", "redacted", "set", "unset", "empty", "blank", "stored", "saved", "encrypted",
    "hashed", "the", "not", "too", "still", "being", "now", "also", "same", "different", "weak", "strong", "long",
    "short", "private", "public", "mandatory", "changed", "reset", "rotated", "sent", "shown", "visible", "hidden",
    "valid", "fine", "good", "bad", "there", "here", "generated", "created", "used", "needs", "should", "must",
    "will", "can", "could", "would", "may", "might", "and", "but", "for", "with", "without", "from", "into", "via",
    "manager", "managers", "management", "rotation", "policy", "policies", "field", "fields", "file", "files",
    "store", "vault", "env", "environment", "variable", "variables", "handling", "check", "checks", "flow", "length",
    "format", "reuse", "expiry", "scope", "scopes", "header", "headers", "value", "values", "never", "always", "only",
    "every", "each", "any", "all", "our", "your", "their", "this", "that", "these", "those", "auth", "login",
}
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
_LONG = re.compile(r"[A-Za-z0-9_+=/-]{32,}")
_WORDY = re.compile(r"^[A-Za-z]+(?:[_-][A-Za-z0-9]{1,14})*$")

# .env values that are plainly not secrets and would otherwise wreck ordinary rule text.
_HARMLESS = {
    "true", "false", "yes", "no", "on", "off", "development", "production", "staging", "localhost", "test", "testing",
    "debug", "info", "warning", "warn", "error", "enabled", "disabled", "local", "default", "none", "null", "dev", "prod",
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


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _card(m) -> str:
    digits = re.sub(r"\D", "", m.group(0))
    return REDACTED if 13 <= len(digits) <= 19 and _luhn(digits) else m.group(0)


# ---------- .env files ----------

_ENV_FILE = re.compile(r"^(?:\.env(?:\..+)?|.+\.env|\.envrc|\.dev\.vars|\.flaskenv|\.secrets?(?:\..+)?)$")
_ENV_EXAMPLE = re.compile(r"\.(example|sample|template|dist|defaults?)$")


def _env_line_value(line: str) -> tuple:
    """`export NAME='v' # note` -> ("NAME", "v")"""
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None, None
    name, raw = line.split("=", 1)
    name = re.sub(r"^\s*export\s+", "", name).strip()
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        end = raw.find(raw[0], 1)
        val = raw[1:end] if end > 0 else raw[1:]
    else:
        val = re.split(r"\s+#", raw, 1)[0].strip()
    return name, val


def _worth_hiding(val: str) -> bool:
    """A value of a variable whose name doesn't say secret: hide data-like values, keep plain words, hosts and URLs."""
    if len(val) < 6 or val.lower() in _HARMLESS:
        return False
    if re.fullmatch(r"[A-Za-z]+(?:[ _-][A-Za-z]+)*", val):
        return False  # postgres, us-east, my_service
    if re.fullmatch(r"\d{1,5}", val) or re.fullmatch(r"\d+(?:\.\d+){1,3}", val):
        return False  # ports, timeouts, versions, IPs
    if re.match(r"^[a-z][a-z0-9+.-]*://", val, re.I) and "@" not in val:
        return False  # plain URLs (a URL with credentials is caught by _URL_CRED anyway)
    if re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", val) and not re.search(r"\d{4,}", val):
        return False  # host names
    if re.fullmatch(r"[./~][\w./-]*", val):
        return False  # paths
    return True


def env_values(root: str | None) -> list:
    """Literal values from the project's .env files (never .env.example and friends), longest first."""
    if not root:
        return []
    if root in _env_cache:
        return _env_cache[root]
    values = set()
    skip_dirs = {".git", "node_modules", "vendor", "dist", "build", ".venv", "venv", "__pycache__", ".next", "target"}
    base_depth = root.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        if dirpath.count(os.sep) - base_depth >= 7:
            dirnames[:] = []
        for fname in filenames:
            if not _ENV_FILE.match(fname) or _ENV_EXAMPLE.search(fname):
                continue
            try:
                with open(os.path.join(dirpath, fname), encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        name, val = _env_line_value(line)
                        if not name or not val or val.lower() in _HARMLESS:
                            continue
                        if secret_name(name):
                            if len(val) >= 3:
                                values.add(val)
                        elif _worth_hiding(val):
                            values.add(val)
            except OSError:
                continue
    out = sorted(values, key=len, reverse=True)
    _env_cache[root] = out
    return out


# ---------- scrub ----------

def _assign(m) -> str:
    name, sep, q, val = m.group(1), m.group(2), m.group(3), m.group(4)
    if not secret_name(name) or val.startswith(("[REDACTED", "$", "<", "{")):
        return m.group(0)
    return name + sep + q + REDACTED + q


def _prose(m) -> str:
    noun, sep, q, val = m.group(1), m.group(2), m.group(3), m.group(4)
    if val.startswith(("[", "<", "$", "`")) or val.lower().strip(".:!?") in _ORDINARY:
        return m.group(0)
    has_digit, has_alpha = bool(re.search(r"\d", val)), bool(re.search(r"[A-Za-z]", val))
    plain = not re.search(r"[:=#]|\b(?:is|was|are|were)\b|\s-\s", sep)
    if plain:
        codeish = re.search(r"(?i)pin|otp|code|cvv|cvc", noun)
        if not ((codeish and has_digit) or (has_digit and has_alpha)):
            return m.group(0)  # "pass 100%", "secret management", "api key rotation"
    return noun + sep + q + REDACTED + q


_LOGIN_ONLY = {"docker", "podman", "nerdctl", "buildah", "skopeo", "helm", "oc"}


def _pw_program(m) -> str:
    if m.group(1).lower() in _LOGIN_ONLY and not re.search(r"\blogin\b", m.group(2)):
        return m.group(0)  # `docker run -p 8080:80` is a port, not a password
    return m.group(1) + _SHORT_PW.sub(lambda x: x.group(1) + " " + x.group(2) + REDACTED + x.group(2), m.group(2))


def scrub(text, root: str | None = None):
    if not isinstance(text, str) or not text:
        return text
    s = text
    for val in env_values(root):
        if val not in s:
            continue
        if len(val) < 8 and re.fullmatch(r"[A-Za-z0-9]+", val):
            # short values: whole tokens only, so a PIN of 4821 doesn't eat part of 148210
            s = re.sub(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(val), REDACTED, s)
        else:
            s = s.replace(val, REDACTED)
    for pat in _KNOWN:
        s = pat.sub(REDACTED, s)
    s = _URL_CRED.sub(lambda m: m.group(1) + REDACTED + "@", s)
    s = _AUTH_HEADER.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + REDACTED, s)
    s = _BEARER.sub(lambda m: m.group(1) + " " + REDACTED, s)
    s = _USER_PASS.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + m.group(4) + ":" + REDACTED + m.group(3), s)
    s = _FLAG.sub(lambda m: m.group(1) + m.group(2) + REDACTED + m.group(2), s)
    s = _PW_PROGRAMS.sub(_pw_program, s)
    s = _ASSIGN.sub(_assign, s)
    s = _PROSE.sub(_prose, s)
    s = _CARD.sub(_card, s)
    s = _SSN.sub(REDACTED, s)
    s = _IBAN.sub(lambda m: REDACTED if re.search(r"\d{6,}", m.group(0).replace(" ", "")) else m.group(0), s)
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
