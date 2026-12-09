"""The rules of the ledger. The model proposes; this file decides.

Write rules (after LEDGER, arXiv 2611.20927):
  grounding   an explicit rule must quote the person's words, checked against the prompts the hook saw
  restate     same key, same scope, same text: add provenance only
  supersede   same key, same scope, at least equal authority: the old rule ends, the new one starts
  conflict    same key, same scope, lower authority: the new rule waits as unresolved, the old one stays
  coexist     same key, different scope: both live, each where it applies
Lessons from failures start as candidates and are promoted only on evidence.
Every event id is processed once.
"""
from __future__ import annotations

import os
import re

import conditions
import matching
import scan
from scrub import scrub
from store import LIVE, find_rule, git, live_rules, new_rule_id, now_iso, seen_before, short_hash

AUTH = {"explicit": 3, "doc": 2, "observed": 2, "inferred": 1}
INTERNAL_PATHS = [".claude/nsit/**"]
GENERATED_RULE_FILES = [".claude/rules/nsit-*.md"]  # protected only when the file carries the plugin's marker
SPEAKER_NOT_STATED = "speaker not stated"


# ---------- small helpers ----------

def _words(s: str) -> list:
    """Lower-case words, keeping dots and slashes inside them (build.js, src/routes) but not at their edges, so
    "lockfile." at the end of the person's sentence matches "lockfile" at the end of a quote."""
    out = []
    for w in re.findall(r"[a-z0-9_./@:+-]+", (s or "").lower().replace("’", "'")):
        w = w.strip(".:/-+@")
        if w:
            out.append(w)
    return out


def _norm(s: str) -> str:
    return " ".join(_words(s))


def slug_key(text: str) -> str:
    stop = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "or", "is", "are", "be", "we", "our", "this",
            "that", "it", "with", "always", "never", "don't", "do", "not", "use", "please", "should", "must"}
    words = [w for w in _words(text) if w not in stop][:5]
    return "-".join(words)[:60] or "rule"


def _scope(paths=None, commands=None, tasks=None) -> dict:
    return {"paths": sorted(set(paths or [])), "commands": sorted(set(commands or [])),
            "tasks": sorted(set(t.lower() for t in (tasks or [])))}


def _same_scope(a: dict, b: dict) -> bool:
    return _scope(**(a or {})) == _scope(**(b or {}))


def _anchors(text: str) -> list:
    out = []
    for span in scan.code_spans(text or ""):
        out.extend(scan._path_tokens(span))
    return sorted(set(out))


def _who_default(root: str) -> str:
    # Not the git author: whoever is typing to Claude may not be the person the checkout is configured for.
    return SPEAKER_NOT_STATED


def grounded(quote: str, rt: dict, root: str | None = None) -> dict | None:
    """The message of the person's that contains the quote word for word, or None.

    Contiguous only (case and punctuation aside): "integer dollars, never cents" is not grounded by "integer
    cents, never dollars", though every word is there. Only the current session's messages count, and generated
    files never do."""
    q = _words(scrub(quote, root))
    if not q:
        return None
    qs = " %s " % " ".join(q)
    prompts = rt.get("prompts") or []
    if not prompts:
        return None
    session = prompts[-1].get("session")
    for p in reversed(prompts):
        if p.get("session") != session:
            continue
        if qs in " %s " % " ".join(_words(p.get("text", ""))):
            return p
    return None


_STOPWORDS = {"the", "and", "for", "with", "this", "that", "are", "was", "were", "you", "our", "your", "its", "but",
              "not", "use", "using", "please", "now", "here", "there", "all", "any", "can", "will", "just", "also",
              "into", "from", "then", "than", "when", "what", "have", "has", "had", "should", "must", "always",
              "never", "don", "dont", "does", "did", "okay", "thanks", "thank", "sure", "yes", "let", "lets"}
_PROHIBIT_CUE = re.compile(r"(?i)\b(never|don'?t|do not|dont|no more|not|stop|avoid|alone|freeze|frozen|forbid\w*|"
                           r"ban(?:ned)?|must ?n[o']t|shouldn'?t|should not|only|instead|rather than|without|hands off|"
                           r"off[- ]limits|keep out|no)\b")
_END_CUE = re.compile(r"(?i)\b(no longer|anymore|any more|can now|you can|go ahead|(?:is|it'?s|are) (?:fine|ok|okay)|"
                      r"allowed|ok(?:ay)? to|lift\w*|unfreez\w*|unblock\w*|done with|drop|remove|forget|"
                      r"(?:does ?n[o']t|doesn'?t) apply|not needed|no need|stop blocking|ignore|is over|ended|finished|"
                      r"scrap|cancel\w*|revert|undo|is off|turned off|feel free)\b")
_RULE_WORDS = re.compile(r"(?i)\b(rule|freeze|block|restriction|ban)\b")


def _content(text: str) -> set:
    """Loose stems of the meaningful words: what a quote and a rule must share to be about the same thing."""
    return {w[:5] for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 3 and w not in _STOPWORDS}


def _event_once(r: dict, event_id: str | None) -> bool:
    """True the first time this rule sees this event id."""
    if not event_id:
        return True
    seen = r.setdefault("seen_events", [])
    if event_id in seen:
        return False
    seen.append(event_id)
    del seen[:-50]
    return True


def _end(r: dict, status: str, reason: str) -> None:
    r["status"] = status
    r["ended"] = {"at": now_iso(), "reason": reason}


def _history(r: dict, note: str) -> None:
    r.setdefault("history", []).append("%s: %s" % (now_iso()[:10], note))


def _new_rule(led: dict, root: str, **kw) -> dict:
    r = {
        "id": new_rule_id(led), "key": kw.get("key"), "text": kw.get("text", "").strip(),
        "why": (kw.get("why") or "").strip() or "not stated", "who": kw.get("who") or _who_default(root),
        "when": now_iso(), "commit": git(root, "rev-parse", "--short", "HEAD"),
        "quote": kw.get("quote"), "source": kw.get("source") or {"kind": "user"},
        "evidence": kw.get("evidence", "inferred"), "status": kw.get("status", "active"),
        "enforcement": kw.get("enforcement", "remind"),
        "scope": kw.get("scope") or _scope(), "until": kw.get("until"),
        "check": kw.get("check") or {"commands": [], "paths": []},
        "anchors": _anchors(kw.get("text", "")), "supersedes": [], "superseded_by": None,
        "counts": {"applied": 0, "violations": 0, "blocked": 0}, "seen_events": [],
    }
    for k in ("alternative", "candidate_reason", "unresolved_reason", "placement"):
        if kw.get(k):
            r[k] = kw[k]
    led["rules"].append(r)
    return r


def _supersede(old: dict, new: dict, reason: str) -> None:
    _end(old, "superseded", reason)
    old["superseded_by"] = new["id"]
    if old["id"] not in new["supersedes"]:
        new["supersedes"].append(old["id"])


# ---------- recording a rule ----------

def add_rule(root: str, led: dict, rt: dict, text: str, why: str = "", quote: str = "", who: str = "",
             key: str = "", paths=None, commands=None, tasks=None, until_raw: str = "", block_cmds=None,
             block_paths=None, replaces: str = "", replaces_line: str = "", inferred: bool = False) -> tuple:
    msgs = []
    block_cmds = [c.strip() for c in block_cmds or [] if c.strip()]
    block_paths = [p.strip() for p in block_paths or [] if p.strip()]
    paths = list(paths or []) or list(block_paths)
    prompt = grounded(quote, rt, root) if quote and not inferred else None
    about = " ".join([text, key or ""] + list(block_cmds) + list(block_paths))
    if prompt and (len(_words(quote)) < 2 or not (_content(quote) & _content(about))):
        prompt = None
        msgs.append("The quote is in the person's messages but doesn't say this rule (it must be their words about "
                    "it, not any phrase they wrote), so this is kept as inferred.")
        quote_unrelated = True
    else:
        quote_unrelated = False
    if inferred:
        evidence = "inferred"
    elif prompt:
        evidence = "explicit"
    elif quote_unrelated:
        evidence = "inferred"
    else:
        evidence = "inferred"
        msgs.append("The quote is not word for word in any of the person's messages this session, so this is kept "
                    "as inferred (a reminder, never a block). Pass --quote with an exact, unbroken part of what they "
                    "wrote to make it explicit." if quote else
                    "No --quote given, so this is kept as inferred (a reminder, never a block). "
                    "Pass --quote with the person's exact words to make it explicit.")
    until = conditions.snapshot(conditions.parse(until_raw), root) if until_raw else None
    scope = _scope(paths, commands, tasks)
    key = (key or slug_key(text)).strip().lower()
    same_text = [r for r in live_rules(led) if r.get("key") == key and _same_scope(r.get("scope"), scope)
                 and _norm(r["text"]) == _norm(text) and not r.get("conflicts_with")]
    inherited = False
    if same_text and not (block_cmds or block_paths):
        # the same rule said again without its block: the block stands (only `nsit retire` lifts it)
        chk = same_text[0].get("check") or {}
        block_cmds, block_paths = list(chk.get("commands") or []), list(chk.get("paths") or [])
        inherited = bool(block_cmds or block_paths)
    if same_text and not until_raw and same_text[0].get("until"):
        until = same_text[0]["until"]
    forbids = bool(_PROHIBIT_CUE.search(quote or "")) or inherited
    enforcement = "block" if (block_cmds or block_paths) and evidence == "explicit" and forbids else "remind"
    if (block_cmds or block_paths) and evidence != "explicit":
        msgs.append("Not enforced as a block: only the person's own explicit words can create a block.")
    elif (block_cmds or block_paths) and not forbids:
        msgs.append("Not enforced as a block: the quoted words don't forbid anything (no \"never\", \"don't\", "
                    "\"leave ... alone\", \"only\", \"instead\"...). Quote the words where the person rules it out.")
    source = {"kind": "user" if evidence == "explicit" else "claude",
              "ref": ("prompt %s" % prompt.get("id")) if prompt else "Claude's reading of the conversation"}

    # restate: same key, same scope, same text, same end and same enforcement. A freeze extended from v2 to v3
    # keeps its words but is a new decision, so it replaces the old one below instead of being a no-op.
    for r in live_rules(led):
        if r.get("key") == key and _same_scope(r.get("scope"), scope) and _norm(r["text"]) == _norm(text) \
                and _same_terms(r, until, block_cmds, block_paths) and not r.get("conflicts_with"):
            if quote and quote != r.get("quote"):
                _history(r, 'restated: "%s"' % quote)
            if AUTH.get(evidence, 1) > AUTH.get(r.get("evidence"), 1):
                r["evidence"], r["quote"], r["source"] = evidence, quote, source
                if enforcement == "block":
                    r["enforcement"] = "block"
            _mark_capture_done(rt, "restated " + r["id"])
            return r, ["Already recorded as %s; nothing changed." % r["id"]] + msgs

    new = _new_rule(led, root, key=key, text=text, why=why, quote=quote, who=who, source=source,
                    evidence=evidence, scope=scope, until=until,
                    check={"commands": block_cmds, "paths": block_paths}, enforcement=enforcement)

    targets = []
    if replaces:
        old = find_rule(led, replaces)
        if not old:
            msgs.append("--replaces %s: no such rule." % replaces)
        elif old.get("status") not in LIVE:
            msgs.append("%s had already ended (%s); nothing to replace." % (old["id"], old["status"]))
        else:
            targets.append(old)
    targets += [r for r in live_rules(led) if r is not new and r not in targets and r.get("key") == key
                and _same_scope(r.get("scope"), scope)]
    for old in targets:
        lifts_block = old.get("enforcement") == "block" and new.get("enforcement") != "block" and \
            not _END_CUE.search(quote or "") and not _PROHIBIT_CUE.search(quote or "")
        if AUTH.get(evidence, 1) >= AUTH.get(old.get("evidence"), 1) and not lifts_block:
            _supersede(old, new, "replaced by %s" % new["id"])
            msgs.append("Replaced %s (%s)." % (old["id"], old["text"]))
        elif lifts_block:
            new["status"] = "unresolved"
            new["conflicts_with"] = old["id"]
            new["unresolved_reason"] = "would lift %s's block, but the quoted words don't end or change it" % old["id"]
            msgs.append("Kept as unresolved: it would lift the block of %s, and the quote doesn't say the person ended "
                        "it. Quote their words lifting it, or use `nsit retire`." % old["id"])
        else:
            new["status"] = "unresolved"
            new["conflicts_with"] = old["id"]
            new["unresolved_reason"] = "conflicts with %s, which has stronger evidence (%s)" % (old["id"], old["evidence"])
            msgs.append("Kept as unresolved: it conflicts with %s, which the person stated explicitly. "
                        "Ask the person which one holds." % old["id"])
    for r in live_rules(led):
        if r is not new and r.get("key") == key and r not in targets:
            msgs.append("Kept alongside %s, which covers a different scope (%s)." % (r["id"], _scope_text(r)))

    if replaces_line:
        msgs.append(_replace_line(root, led, new, replaces_line))
    else:
        terms = list(block_cmds) + [matching.head_of(c) for c in block_cmds] + scan.code_spans(text)
        for old in targets:
            terms += scan.code_spans(old.get("text", ""))
        related = scan.related_lines(root, terms)
        if related:
            msgs.append("Hand-written lines mention the same thing. If one now contradicts this rule, replace it "
                        "(run again with --replaces-line FILE:LINE, or edit it):")
            msgs += ["  %s:%d: %s" % (x["file"], x["line"], x["text"][:160]) for x in related[:6]]
    if until and until["kind"] == "text":
        new["status"] = "unresolved" if new["status"] == "active" else new["status"]
        new["unresolved_reason"] = new.get("unresolved_reason") or "its end can't be checked automatically"
    _mark_capture_done(rt, "added " + new["id"])
    return new, msgs


def _same_terms(r: dict, until: dict | None, block_cmds: list, block_paths: list) -> bool:
    ru, nu = r.get("until") or {}, (until or r.get("until") or {})
    if (ru.get("kind"), ru.get("arg")) != (nu.get("kind"), nu.get("arg")):
        return False
    chk = r.get("check") or {}
    return sorted(chk.get("commands") or []) == sorted(block_cmds) and \
        sorted(chk.get("paths") or []) == sorted(block_paths)


def _scope_text(r: dict) -> str:
    import render

    return render.scope_phrase(r)


def _replace_line(root: str, led: dict, new: dict, spec: str) -> str:
    m = re.match(r"^(.+):(\d+)$", spec.strip())
    if not m:
        return "--replaces-line needs FILE:LINE."
    rel, n = m.group(1), int(m.group(2))
    if rel not in scan.instruction_files(root) or scan.is_owned_file(root, rel):
        return "--replaces-line: %s is not a hand-written instruction file." % rel
    lines = scan.read_lines(root, rel)
    if not (1 <= n <= len(lines)) or not lines[n - 1].strip() or scan.RULE_TAG.search(lines[n - 1]):
        return "--replaces-line: %s:%d is not a hand-written line." % (rel, n)
    import render

    old_text = lines[n - 1].strip()
    indent = re.match(r"^(\s*)", lines[n - 1]).group(1)
    new["placement"] = {"file": rel}
    _history(new, "replaced the hand-written line %s:%d: %s" % (rel, n, old_text[:200]))
    for r in live_rules(led):
        if r.get("evidence") == "doc" and (r.get("source") or {}).get("line_text") == old_text:
            _supersede(r, new, "its line in %s was replaced by %s" % (rel, new["id"]))
    lines[n - 1] = indent + scrub(render.rule_line(new), root)
    from store import atomic_write

    atomic_write(os.path.join(root, rel), "\n".join(lines))  # only the replaced line is the plugin's
    return "Replaced %s:%d in place." % (rel, n)


def _mark_capture_done(rt: dict, how: str) -> None:
    for p in reversed(rt.get("prompts") or []):
        if p.get("capture") == "pending":
            p["capture"] = how
            break


# ---------- lessons from failures ----------

# Zero tests is never a pass. "10 passing" is not "0 passing"; one Go package with [no test files] among packages
# that ran tests is not zero either: a zero-test signal counts only when nothing shows a test ran.
_NO_TESTS = re.compile(r"(?im)(collected 0 items|no tests ran|no tests found|no test files|(?<![\d.])ran 0 tests|"
                       r"(?<![\d.])0 passing|no tests to run|testing: warning: no tests|(?<![\d.])0 tests? (?:passed|run)|"
                       r"no test suites found|tests:\s+0 total|running 0 tests|(?<![\d.])0 examples?\b|"
                       r"no tests executed|tests run: 0\b|^# tests 0\b|no test is available|(?<![\d.])0 tests?, |"
                       r"executed 0 tests?|(?<![\d.|])0 passed\b|test files\s+0\b)")
_SOME_TESTS = re.compile(r"(?im)((?<![\d.])[1-9]\d* (?:passed|passing|tests? passed|examples?\b|tests?, |tests? completed|"
                         r"specs?\b)|\bran [1-9]\d* tests?|^# (?:pass|tests) [1-9]|tests run: [1-9]|executed [1-9]\d* tests?|"
                         r"^ok\s+\S+\s+(?:\(cached\)|[\d.]+m?s)(?![^\n]*no tests to run)|tests:\s+[1-9]\d* passed|"
                         r"running [1-9]\d* tests?|^PASS\s+\S|collected [1-9]\d* items?)")


def ran_zero_tests(output: str) -> bool:
    return bool(_NO_TESTS.search(output or "")) and not _SOME_TESTS.search(output or "")
# What a failure says, as a fixed label. The plugin keeps the label, never the command's output, so nothing the
# output contained (a PIN, a token, a customer's data) can end up on disk. First match wins.
_SIGNALS = [
    (re.compile(r"(?i)(timed? ?out|ETIMEDOUT|ECONNRESET|ECONNREFUSED|EAI_AGAIN|could not resolve host|"
                r"network is unreachable|temporary failure|rate limit|\b429\b|\b503\b|\b502\b|"
                r"connection reset|TLS handshake|socket hang up)"), "transient", "network error or timeout"),
    (re.compile(r"(?i)(command not found|: not found\b|exit code 127|is not recognized as)"), "command",
     "command not found"),
    (re.compile(r"(?i)(configured to use|use (?:pnpm|yarn|npm|bun) instead|only allows|ERR_PNPM|lockfile)"),
     "command", "the project uses a different tool"),
    (re.compile(r"(?i)(needs an interactive terminal|requires a tty|not a tty|stdin is not a terminal|watch mode)"),
     "command", "needs an interactive terminal"),
    (re.compile(r"(?!)"), "no-tests", "no tests ran"),  # decided by ran_zero_tests(), below
    (re.compile(r"(?i)(missing script|unknown command|unknown option|unrecognized option|no such option|usage:|"
                r"Usage Error|no rule to make target)"), "command", "unknown command, script or option"),
    (re.compile(r"(?i)(no such file or directory|file or directory not found|ENOENT|could not find|does not exist|"
                r"cannot find module|no module named|not installed|not a git repository)"), "command",
     "a file, folder, module or tool is missing"),
    # Real test or type-check failures (not pnpm's generic "Test failed", which any non-zero exit prints).
    (re.compile(r"(?i)([1-9]\d* failed|# fail [1-9]|\bnot ok \d+|assertionerror|failures?:|"
                r"expected .* (?:to|but)|(?-i:\bFAIL\b)|error TS\d+|[1-9]\d* errors? found|"
                r"traceback \(most recent call last\))"), "checks", "tests or checks failed"),
]
# Kinds of failure that show the command itself was wrong. Only these can turn into a block.
WRONG_COMMAND = ("command", "no-tests")
_OPS = {
    "test": {"test", "tests", "spec", "pytest", "jest", "vitest", "mocha", "rspec", "phpunit", "unittest", "ava", "tap"},
    "build": {"build", "compile", "bundle", "tsc", "webpack", "vite", "rollup", "esbuild", "package", "assemble"},
    "lint": {"lint", "eslint", "ruff", "flake8", "pylint", "rubocop", "golangci-lint", "clippy", "stylelint"},
    "format": {"format", "fmt", "prettier", "black", "gofmt", "rustfmt"},
    "install": {"install", "i", "ci", "add", "sync", "restore", "bundle-install"},
    "typecheck": {"typecheck", "type-check", "mypy", "pyright", "types"},
    "run": {"start", "dev", "serve", "run-dev", "server"},
    "migrate": {"migrate", "migration", "migrations", "db:migrate"},
    "deploy": {"deploy", "release", "publish"},
}


def _ops_of(cmd: str) -> set:
    found = set()
    for toks in matching.simple_commands(cmd):
        if os.path.basename(toks[0]) in ("git", "cd", "echo", "ls", "cat", "nsit", "pwd", "which"):
            continue
        for t in toks[:4]:
            base = os.path.basename(t).lower()
            parts = set(re.split(r"[:._-]", base)) | {base}
            for op, words in _OPS.items():
                if parts & words:
                    found.add(op)
        if len(toks) >= 2 and toks[0] in ("go", "cargo", "dotnet", "mvn", "gradle", "./gradlew", "swift", "mix"):
            for op, words in _OPS.items():
                if toks[1].lower() in words:
                    found.add(op)
    return found


def classify_failure(text: str) -> tuple:
    """-> (kind, label). kind: transient | command | no-tests | checks | unknown."""
    if ran_zero_tests(text) and not _SIGNALS[0][0].search(text or ""):
        return "no-tests", "no tests ran"
    for pat, kind, label in _SIGNALS:
        if pat.search(text or ""):
            return kind, label
    return "unknown", "failed"


def failure_kind(error: str) -> str:
    return classify_failure(error)[0]


def _main_command(cmd: str) -> list:
    """The simple command that does the work: `cd api && npm test` -> ['npm', 'test']."""
    cmds = matching.simple_commands(cmd)
    for toks in cmds:
        if os.path.basename(toks[0]) not in _NOT_THE_JOB:
            return toks
    return cmds[0] if cmds else []


_NOT_THE_JOB = {"cd", "pushd", "popd", "echo", "printf", "ls", "cat", "pwd", "which", "true", "export", "set",
                "source", ".", "sleep", "clear", "nsit"}


def block_pattern(failed: str, worked: str) -> str | None:
    """The narrowest form of the failed command that still matches it and does not match the command that worked.
    `pytest tests/legacy` vs `pytest tests/current` -> `pytest tests/legacy` (never `pytest`, which would block the
    fix). None if no form separates them."""
    toks = _main_command(failed)
    if not toks:
        return None
    toks = [os.path.basename(toks[0])] + toks[1:]
    start = len(matching.head_of(" ".join(matching.shlex.quote(t) for t in toks)).split()) or 1
    for k in range(start, len(toks) + 1):
        pattern = " ".join(matching.shlex.quote(t) for t in toks[:k])
        if matching.command_matches(pattern, failed) and not matching.command_matches(pattern, worked):
            return pattern
    return None


def learn(root: str, led: dict, rt: dict, failed_id: str, worked_id: str, lesson: str, why: str = "",
          key: str = "") -> tuple:
    f = next((x for x in rt["failures"] if x.get("id") == failed_id), None)
    w = next((x for x in rt["successes"] if x.get("id") == worked_id), None)
    reasons = []
    if not f:
        reasons.append("no recorded failure %s" % failed_id)
    if not w:
        reasons.append("no recorded success %s" % worked_id)
    if f and w:
        if job_dir(f["cmd"], f.get("cwd"), root) != job_dir(w["cmd"], w.get("cwd"), root):
            reasons.append("the two commands ran in different folders")
        if w.get("ts", "") < f.get("ts", ""):
            reasons.append("the working command ran before the failure")
        if f.get("session") != w.get("session"):
            reasons.append("the two commands ran in different sessions")
        if _norm(f["cmd"]) == _norm(w["cmd"]):
            reasons.append("it is the same command; a retry that passed is not a lesson")
        if f.get("kind") == "transient":
            reasons.append("the failure looks transient (network or timeout)")
        if f.get("kind") == "checks":
            reasons.append("the command ran and its checks failed: that is a code problem, not a wrong command")
        if not (_ops_of(f["cmd"]) & _ops_of(w["cmd"])):
            reasons.append("they don't look like the same operation (%s vs %s)" % (
                ", ".join(sorted(_ops_of(f["cmd"]))) or "unknown", ", ".join(sorted(_ops_of(w["cmd"]))) or "unknown"))
    if f:
        f["handled"] = "learned"
    promoted = not reasons
    pattern = block_pattern(f["cmd"], w["cmd"]) if f and w else None
    blocks = bool(promoted and pattern and f.get("kind") in WRONG_COMMAND)
    head = pattern or (matching.head_of(f["cmd"]) if f else "")
    key = (key or ("cmd:" + head if head else slug_key(lesson))).lower()
    cwd_rel = (job_dir(f["cmd"], f.get("cwd"), root) or "(unknown)") if f else "."
    ref = ("`%s` failed (%s) and then `%s` worked, in %s, %s" % (
        f["cmd"], f.get("signal") or f.get("kind") or "failed", w["cmd"], cwd_rel, f.get("ts", "")[:10])
        if f and w else "incomplete evidence")
    folder = cwd_rel if cwd_rel and cwd_rel not in (".", "") and not cwd_rel.startswith("(") else None
    new = _new_rule(led, root, key=key, text=lesson, why=why, who="observed by the plugin",
                    source={"kind": "observed", "ref": ref, "failed": failed_id, "worked": worked_id},
                    evidence="observed" if promoted else "inferred",
                    status="active" if promoted else "candidate",
                    enforcement="block" if blocks else "remind",
                    check={"commands": [pattern] if blocks else [], "paths": []},
                    scope=_scope([folder + "/**"] if folder else None),
                    alternative=w["cmd"] if w else None,
                    candidate_reason="; ".join(reasons) if reasons else None)
    msgs = []
    if promoted:
        for old in live_rules(led):
            if old is not new and old.get("key") == key and _same_scope(old.get("scope"), new["scope"]):
                if AUTH.get(old.get("evidence"), 1) <= AUTH["observed"]:
                    _supersede(old, new, "replaced by the newer lesson %s" % new["id"])
                    msgs.append("Replaced %s." % old["id"])
                else:
                    new["status"] = "unresolved"
                    new["conflicts_with"] = old["id"]
                    new["unresolved_reason"] = "conflicts with %s, which the person stated" % old["id"]
        where = " in `%s/`" % folder if folder else ""
        if blocks:
            msgs.insert(0, "Kept lesson %s. `%s` is now blocked%s, with `%s` given as the alternative." % (
                new["id"], pattern, where, w["cmd"]))
        else:
            why_not = ("no form of `%s` can be blocked without also blocking `%s`" % (f["cmd"], w["cmd"])
                       if not pattern else "the failure (%s) doesn't show the command itself was wrong" % (
                           f.get("signal") or f.get("kind")))
            msgs.insert(0, "Kept lesson %s as a reminder%s, not a block: %s." % (new["id"], where, why_not))
        for x in scan.related_lines(root, [head]):
            if not matching.command_in_line(head, x["text"]):
                continue
            item = {"file": x["file"], "line": x["line"], "text": x["text"], "ref": head, "kind": "command",
                    "problem": "`%s` fails in this project; `%s` works" % (head, w["cmd"]), "rule": new["id"],
                    "expect": " ".join(_main_command(w["cmd"]))[:160], "key": "repair:%s:%s" % (x["file"], head),
                    "line_hash": short_hash(x["text"].strip()), "seen": line_hashes(root, x["file"])}
            item["id"] = item_id(item)
            if not any(r.get("key") == item["key"] for r in rt["repairs"]):
                rt["repairs"].append(item)
            msgs.append("Correct this line (don't delete it): %s:%d: %s" % (x["file"], x["line"], x["text"][:160]))
    else:
        msgs.append("Kept as candidate %s, not a rule: %s." % (new["id"], "; ".join(reasons)))
    return new, msgs


def dismiss(rt: dict, failed_id: str, reason: str, quote: str = "", root: str | None = None) -> str:
    for f in rt["failures"]:
        if f.get("id") == failed_id:
            f["handled"] = "dismissed: " + (reason or "no reason given")
            return "Dismissed %s." % failed_id
    for it in (rt.get("stale") or []) + (rt.get("repairs") or []):
        if item_id(it) != failed_id:
            continue
        about = " ".join([it.get("text") or "", it.get("ref") or ""])
        ok = quote and grounded(quote, rt, root) and len(_words(quote)) >= 2 and \
            (_END_CUE.search(quote) or _content(quote) & _content(about))
        if not ok:
            return ("Refused: %s is an instruction line that went out of date, and only the person can say it isn't "
                    "needed. Pass --quote with their words from this session saying so." % failed_id)
        it["done"], it["dismissed"] = True, '%s (the person: "%s")' % (reason or "not needed", quote)
        return "Dismissed %s: %s:%d won't be asked about again." % (failed_id, it["file"], it["line"])
    return "No recorded failure or outdated line %s." % failed_id


def skip(rt: dict, reason: str) -> str:
    for p in reversed(rt.get("prompts") or []):
        if p.get("capture") == "pending":
            p["capture"] = "skipped: " + (reason or "not a lasting decision")
            return "Noted: nothing to keep from that message."
    return "Nothing was waiting to be recorded."


def retire(root: str, led: dict, rt: dict, rid: str, reason: str, quote: str = "") -> str:
    r = find_rule(led, rid)
    if not r:
        return "No rule %s." % rid
    if r.get("status") not in LIVE + ("candidate",):
        return "%s already ended (%s)." % (rid, r["status"])
    if r.get("evidence") in ("explicit", "doc"):
        p = grounded(quote, rt, root)
        made_by = ((r.get("source") or {}).get("ref") or "").replace("prompt ", "")
        ok = p and p.get("id") != made_by and _norm(quote) not in _norm(r.get("quote") or "") \
            and _END_CUE.search(quote or "") and (
                _content(quote) & _content(" ".join([r.get("text", ""), r.get("key", "")] +
                                                    list((r.get("check") or {}).get("commands") or [])))
                or _RULE_WORDS.search(quote or "") or rid in (quote or ""))
        if not ok:
            return ("Refused: %s was set by the person, so only they can end it. Pass --quote with their own words "
                    "from a later message saying this rule no longer applies (\"you can force-push now\", \"the "
                    "freeze is over\")." % rid)
    _end(r, "expired", (reason or "ended") + (' (the person: "%s")' % quote if quote else ""))
    return "Ended %s." % rid


# ---------- upkeep at session start ----------

def maintain(root: str, led: dict, rt: dict) -> list:
    report = []
    # 1. end conditions
    for r in live_rules(led):
        if not r.get("until"):
            continue
        state, why = conditions.check(r["until"], root)
        if state == "met":
            _end(r, "expired", why)
            report.append("Ended %s (%s): %s." % (r["id"], r["text"][:80], why))
        elif state == "unknown" and r["status"] == "active":
            r["status"] = "unresolved"
            r["unresolved_reason"] = why
        elif state == "not_met" and r["status"] == "unresolved" and r.get("unresolved_reason") == why:
            r["status"] = "active"
    # 2. hand-written prohibitions become watched rules
    hw = list(scan.hand_written_lines(root))
    present = {}
    scopes = {}
    for rel, n, text in hw:
        if rel not in scopes:
            scopes[rel] = scan.file_scope(root, rel)
        for target in scan.prohibitions_in(text):
            k = "doc:%s:%s" % (rel, short_hash(text.strip(), target))
            present[k] = (rel, n, text)
            existing = next((r for r in led["rules"] if r.get("key") == k), None)
            if existing:
                if existing.pop("line_gone", None) and existing.get("status") == "expired":
                    # the line was removed and is written again (a branch switch, a revert): it applies again
                    existing["status"] = "active"
                    existing.pop("ended", None)
                    existing.setdefault("counts", {})["violations"] = 0
                    existing["enforcement"] = "remind"  # first violation pointed out again, the second blocked
                    _history(existing, "its line is back in %s:%d; watched again, violation count restarted" % (rel, n))
                    report.append("%s is back in force: its line is in %s:%d again." % (existing["id"], rel, n))
                continue
            kind = scan.classify_target(target)
            folder = os.path.dirname(rel) if not rel.startswith(".claude/") else ""
            if kind == "path":
                target = re.sub(r"^(\./)+", "", target)
                if target.endswith("/"):
                    target += "**"  # `generated/` = the folder and everything in it
                if folder and not target.startswith(folder + "/") and not target.startswith("/"):
                    target = folder + "/" + target  # `.env` in mobile/CLAUDE.md is mobile/.env
            m = re.search(r"(?i)\b(?:because|since|as|so that)\b(.+)$", text)
            _new_rule(led, root, key=k, text=re.sub(r"^\s*[-*+]\s*", "", text.strip()),
                      why=m.group(1).strip(" .") if m else "written in %s; the reason isn't stated there" % rel,
                      who="written in %s" % rel, scope=_scope(scopes[rel]),
                      source={"kind": "doc", "ref": "%s:%d" % (rel, n), "line_text": text.strip()},
                      evidence="doc", status="active", enforcement="remind",
                      check={"commands": [target] if kind == "command" else [],
                             "paths": [target] if kind == "path" else []})
    for r in led["rules"]:
        if r.get("evidence") != "doc" or not str(r.get("key", "")).startswith("doc:"):
            continue
        if r["key"] not in present:
            r["line_gone"] = True  # remembered, so the rule comes back if the line does
            if r.get("status") in LIVE:
                _end(r, "expired", "its line was removed from %s" % ((r.get("source") or {}).get("ref") or "the file"))
        elif r.get("status") in LIVE:
            rel, n, _t = present[r["key"]]
            r["source"]["ref"] = "%s:%d" % (rel, n)
            r["scope"] = _scope(scopes.get(rel) if rel in scopes else scan.file_scope(root, rel))
    # 3. plugin rules whose paths moved: correct the path, keep the policy
    for r in live_rules(led):
        if r.get("evidence") == "doc":
            continue
        for a in r.get("anchors") or []:
            if os.path.exists(os.path.join(root, a)):
                continue
            new, commit = scan.find_move(root, a)
            if new:
                for field in ("text",):
                    r[field] = r[field].replace(a, new)
                r["scope"]["paths"] = [p.replace(a, new) for p in r["scope"].get("paths", [])]
                r["check"]["paths"] = [p.replace(a, new) for p in r["check"].get("paths", [])]
                r["anchors"] = [new if x == a else x for x in r["anchors"]]
                _history(r, "`%s` moved to `%s`%s; path corrected" % (a, new, " in " + commit if commit else ""))
                report.append("Corrected %s: `%s` moved to `%s`." % (r["id"], a, new))
            elif scan._existed_in_git(root, a) and r["status"] == "active":
                r["status"] = "unresolved"
                r["unresolved_reason"] = "`%s` no longer exists" % a
                report.append("%s refers to `%s`, which no longer exists; check whether it still applies." % (r["id"], a))
    # 4. stale hand-written lines
    old_items = list(rt.get("stale") or [])
    old = {i.get("key"): i for i in old_items}
    items = []
    for it in scan.stale_items(root, hw):
        it["key"] = "stale:%s:%s" % (it["file"], it["ref"])
        it["id"] = item_id(it)
        if it["key"] in old:
            for f in ("prompted", "seen", "dismissed"):
                if old[it["key"]].get(f):
                    it[f] = old[it["key"]][f]
        it.setdefault("seen", None) or it.update(seen=line_hashes(root, it["file"]))
        it["line_hash"] = short_hash(it["text"].strip())
        if it.get("dismissed"):
            it["done"] = True
        items.append(it)
    current = {i["key"] for i in items}
    # A line deleted without a working replacement is still open: it stays until a corrected line is written or the
    # person dismisses it. It is not lost because the file no longer shows it.
    carried = []
    for o in old_items:
        if o.get("key") in current or o.get("done") or o.get("dismissed"):
            continue
        state = repair_state(root, o)
        if state == "done":
            continue
        o["id"], o["state"], o["carried"] = item_id(o), state, True
        items.append(o)
        carried.append(o)
    rt["stale"] = items
    for it in items:
        if it.get("carried") or it.get("done"):
            continue
        report.append("Stale line %s:%d: %s.%s" % (
            it["file"], it["line"], it["problem"],
            " Correct it to `%s` (don't delete the line)." % it["suggestion"] if it.get("suggestion") else
            " Correct it in place; if you can't tell what replaces it, ask the person. Don't just delete it."))
    for it in rt.get("repairs") or []:
        if it.get("done") or it.get("dismissed"):
            continue
        state = repair_state(root, it)
        if state == "done":
            it["done"] = True
        elif it.get("unresolved"):
            it["id"], it["state"] = item_id(it), state
            carried.append(it)
    for it in carried:
        report.append("Still open from an earlier session: %s:%d %s (%s). Ask the person what replaces it and write the "
                      "corrected line; if they say it isn't needed, run `nsit dismiss %s --quote \"<their words>\"`." % (
                          it["file"], it["line"], it["state"], it["problem"], it["id"]))
    return report


# ---------- before an action ----------

def _rule_summary(r: dict) -> str:
    bits = ['%s: "%s"' % (r["id"], r["text"])]
    bits.append("Why: %s." % (r.get("why") or "not stated").rstrip("."))
    if r.get("evidence") == "explicit":
        bits.append('Said by %s on %s%s.' % (r.get("who"), r.get("when", "")[:10],
                                             ' ("%s")' % r["quote"] if r.get("quote") else ""))
    elif r.get("evidence") == "observed":
        bits.append("Learned from: %s." % (r.get("source") or {}).get("ref"))
    elif r.get("evidence") == "doc":
        bits.append("Written in %s." % (r.get("source") or {}).get("ref"))
    if r.get("until"):
        bits.append("Applies %s." % conditions.describe(r["until"]))
    return " ".join(bits)


def is_own_cli(cmd: str) -> bool:
    """A plain `nsit ...` call: one command, no chaining, redirects or command substitution.
    Only this exact shape is approved by the plugin's own hook; anything else goes through normal permissions."""
    in_single = False
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if c == "'":
            in_single = not in_single
        elif not in_single and (c == "`" or cmd.startswith("$(", i) or cmd.startswith("${", i) or c == "\n"):
            return False
        i += 1
    toks = matching.tokenize(cmd)
    if not toks or any(t in (";", "&&", "||", "|", "&", ">", ">>", "<", "(", ")", "|&") for t in toks):
        return False
    first = toks[0]
    plugin_bin = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "nsit")
    return first == "nsit" or os.path.realpath(first) == os.path.realpath(plugin_bin)


def pre_tool(root: str, led: dict, rt: dict, tool: str, tool_input: dict, event_id: str | None,
             cwd: str | None, session: str | None) -> tuple:
    """-> (deny_reasons, context_lines, allow_own_cli)"""
    deny, ctx = [], []
    cmd = tool_input.get("command") if tool == "Bash" else None
    if cmd and is_own_cli(cmd):
        return deny, ctx, True
    paths = []
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        p = tool_input.get("file_path") or tool_input.get("notebook_path")
        if p:
            paths.append(p)
    here = rel_cwd(root, cwd)
    here = None if here.startswith("(") else here
    if cmd:
        paths = matching.bash_write_targets(cmd, here, root)
    hits = matching.target_hits if cmd else matching.path_matches  # rm -rf app touches app/checkout/**
    for p in paths:
        generated = matching.path_matches(GENERATED_RULE_FILES, p, root, cwd) and \
            scan.is_owned_file(root, matching.rel_to_root(p, root, cwd) or "")
        if hits(INTERNAL_PATHS, p, root, cwd) or generated:
            deny.append("never-say-it-twice: `%s` is written by the plugin. Change rules with `nsit` "
                        "(nsit add / retire / list), not by editing the file." % p)
            return deny, ctx, False
    for r in live_rules(led):
        if r.get("conflicts_with"):
            continue  # waits for the person; never acted on next to the rule it contradicts
        chk = r.get("check") or {}
        dirs = matching.static_dirs((r.get("scope") or {}).get("paths"))

        def runs_here(pattern: str) -> bool:
            return any(matching.inside(d, dirs) for d in matching.run_dirs(pattern, cmd, here, root))

        hit = bool(cmd and any(runs_here(c) for c in chk.get("commands") or [])) or \
            bool(paths and chk.get("paths") and any(hits(chk["paths"], p, root, cwd) for p in paths))
        moment = bool(cmd and any(runs_here(c) for c in (r.get("scope") or {}).get("commands") or []))
        if not hit and not moment:
            continue
        if r.get("until"):  # check the rule still holds before acting on it
            state, why = conditions.check(r["until"], root)
            if state == "met":
                _end(r, "expired", why)
                ctx.append("never-say-it-twice: %s no longer applies (%s), so it was ended." % (r["id"], why))
                continue
        first = _event_once(r, event_id)
        if hit:
            if r.get("enforcement") == "block" and r.get("evidence") != "inferred":
                if first:
                    r["counts"]["blocked"] = r["counts"].get("blocked", 0) + 1
                alt = " What works instead: `%s`." % r["alternative"] if r.get("alternative") else ""
                deny.append("Blocked by never-say-it-twice. %s%s If the person says this no longer applies, "
                            "end it with `nsit retire %s --reason ... --quote \"<their words>\"`." % (
                                _rule_summary(r), alt, r["id"]))
            elif r.get("evidence") == "doc":
                if first:
                    r["counts"]["violations"] = r["counts"].get("violations", 0) + 1
                v = r["counts"]["violations"]
                if v >= 2:
                    if r.get("enforcement") != "block":
                        r["enforcement"] = "block"
                        _history(r, "broken %d times, so it is now blocked" % v)
                    if first:
                        r["counts"]["blocked"] = r["counts"].get("blocked", 0) + 1
                    deny.append("Blocked by never-say-it-twice: this written rule has been broken %d times. %s" % (
                        v, _rule_summary(r)))
                else:
                    ctx.append("never-say-it-twice: this goes against a written rule (violation %d; the next one "
                               "will be blocked). %s" % (v, _rule_summary(r)))
            else:
                if first:
                    r["counts"]["applied"] = r["counts"].get("applied", 0) + 1
                ctx.append("never-say-it-twice reminder: %s" % _rule_summary(r))
        elif moment:
            mark = "moment:%s:%s" % (session or "", r["id"])
            if mark not in rt["prompted"]:
                rt["prompted"].append(mark)
                r["counts"]["applied"] = r["counts"].get("applied", 0) + 1
                deny.append("Paused by never-say-it-twice before this command. %s Do that first if it isn't done; "
                            "then run the command again (it won't be paused twice this session)." % _rule_summary(r))
    return deny, ctx, False


# ---------- after an action ----------

_FAILED_OUTPUT = re.compile(r"(?i)(ELIFECYCLE|Test failed|npm ERR!|ERR_PNPM|exited with (?:code )?[1-9]|"
                            r"exit (?:code|status) [1-9]|command failed|needs an interactive terminal|"
                            r"command not found|missing script|no such file or directory|cannot find module)")


def masked_failure(cmd: str, output: str) -> str | None:
    """A piped command that exited 0 only because of the pipe, while its output shows it failed.
    Returns the command before the pipe, or None."""
    if "|" not in matching.strip_redirects(cmd).replace("||", ""):
        return None
    if not _FAILED_OUTPUT.search(output or ""):
        return None
    return matching.before_pipe(cmd) or None


def is_test_command(cmd: str) -> bool:
    return "test" in _ops_of(cmd)


def rel_cwd(root: str, cwd: str | None) -> str:
    if not cwd:
        return "."
    rel = os.path.relpath(os.path.realpath(cwd), os.path.realpath(root))
    return "(outside the project)" if rel.startswith("..") else rel


_ENV_ASSIGN = re.compile(r"(?<![\w./-])([A-Z_][A-Z0-9_]*)=(\"[^\"]*\"|'[^']*'|[^\s;&|()]+)")


def safe_cmd(cmd: str) -> str:
    """The command as kept: values of VAR=value assignments removed (they are where PINs and tokens go)."""
    return _ENV_ASSIGN.sub(lambda m: m.group(1) + "=[REDACTED]", (cmd or "").strip())[:400]


def outcome(cmd: str, output: str, exited_nonzero: bool) -> dict:
    """One verdict for a finished Bash command, used both for what is recorded and for what Claude is told.
    -> {"result": "ok" | "failed", "cmd": the command it is about, "kind", "signal", "masked", "exit"}"""
    target, masked = cmd, False
    if not exited_nonzero:
        m = masked_failure(cmd, output)
        if m:
            target, masked = m, True
    m = re.search(r"(?i)exit code (\d+)", output or "")
    code = int(m.group(1)) if m else None
    zero = is_test_command(target) and ran_zero_tests(output)
    if exited_nonzero or masked or zero:
        kind, signal = classify_failure(output)
        if zero and kind != "transient":
            kind, signal = "no-tests", "no tests ran"
            if not exited_nonzero and not masked and "|" in cmd:
                target = matching.before_pipe(cmd) or cmd
        return {"result": "failed", "cmd": target, "kind": kind, "signal": signal, "masked": masked, "exit": code}
    return {"result": "ok", "cmd": cmd, "kind": None, "signal": None, "masked": False, "exit": 0}


def record_failure(root: str, rt: dict, event_id: str, o: dict, cwd: str, session: str) -> dict:
    cwd = rel_cwd(root, cwd)
    fid = "f-" + short_hash(event_id or o["cmd"], now_iso(), n=6)
    item = {"id": fid, "event": event_id, "cmd": safe_cmd(o["cmd"]), "cwd": cwd, "session": session,
            "ts": now_iso(), "kind": o["kind"], "signal": o["signal"], "exit": o.get("exit")}
    rt["failures"].append(item)
    return item


def record_success(root: str, rt: dict, event_id: str, cmd: str, cwd: str, session: str) -> dict:
    cwd = rel_cwd(root, cwd)
    sid = "s-" + short_hash(event_id or cmd, now_iso(), n=6)
    item = {"id": sid, "event": event_id, "cmd": safe_cmd(cmd), "cwd": cwd, "session": session, "ts": now_iso()}
    rt["successes"].append(item)
    return item


def repair_state(root: str, item: dict) -> str:
    """"done" only when the outdated line is gone AND, where the replacement is known, the file now says it.
    Deleting the line without the replacement is not a repair: the policy it carried would be lost."""
    try:
        with open(os.path.join(root, item["file"]), encoding="utf-8", errors="ignore") as fh:
            lines = fh.read().split("\n")
    except OSError:
        return "is missing (the file was removed)"
    mine, in_block = [], False
    for ln in lines:  # the person's part of the file, plus lines corrected in place; not the generated block
        st = ln.strip()
        if st.startswith(scan.BLOCK_BEGIN):
            in_block = True
        elif st.startswith(scan.BLOCK_END):
            in_block = False
        elif not in_block:
            mine.append(st)
    stale_kind = str(item.get("key", "")).startswith("stale:")
    if item.get("line_hash"):
        still = item["line_hash"] in {short_hash(ln) for ln in mine}
    else:
        still = (item.get("text") or "").strip() in mine
    if still:
        if stale_kind and scan.line_checks_out(root, item["file"], item.get("text") or ""):
            return "done"  # the line was right after all: what it names exists now (script added, path restored)
        return "still says `%s`" % item["ref"]
    want = item.get("suggestion") or item.get("expect")
    seen = set(item.get("seen") or [])
    fresh = [ln for ln in mine if short_hash(ln) not in seen]  # only a line written since counts as the fix
    if not want:
        # Nothing known replaces it (a script that is simply gone): only a corrected line counts. It must be about the
        # same thing as the old line, and name a command or path that works now. Deleting the line loses what it said.
        ref_words = _content(item.get("ref") or "")
        topic = _content(item.get("text") or "") - ref_words
        for ln in fresh:
            if (not topic or topic & _content(ln)) and scan.line_checks_out(root, item["file"], ln):
                return "done"
        return ("was removed, and no corrected line says what replaces `%s` (nothing known does); check it with the "
                "person" % item["ref"])
    if item.get("kind") == "command" or item.get("expect"):
        ok = any(matching.command_in_line(want, ln) for ln in fresh)
    else:
        ok = any(re.search(r"(?<![\w./-])%s(?![\w.-])" % re.escape(want.rstrip("/")), ln) for ln in fresh)
    return "done" if ok else "was removed but no corrected line says `%s` instead" % want


def item_id(it: dict) -> str:
    """A short id for an outdated-line item, for `nsit dismiss`."""
    return it.get("id") or "l-" + short_hash(it.get("key") or "", n=6)


def line_hashes(root: str, rel: str) -> list:
    """Fingerprints of a file's lines now, so a later check can tell a corrected line from one that was there before."""
    return sorted({short_hash(ln.strip()) for ln in scan.read_lines(root, rel) if ln.strip()})


def forget_sessions(rt: dict, keep: str | None = None, drop: str | None = None) -> None:
    """Prompts and commands are needed only inside their own session (quotes are checked against this session's
    messages; a lesson pairs a failure and a fix from one session). Nothing of them is kept across sessions."""
    for key in ("prompts", "failures", "successes"):
        rt[key] = [x for x in rt.get(key) or []
                   if (keep is None or x.get("session") == keep) and (drop is None or x.get("session") != drop)]


def job_dir(cmd: str, cwd_rel: str | None, root: str | None = None) -> str | None:
    """The folder the command's real work runs in: `cd api && npm test` from the root -> `api`."""
    for words, folder, _o in matching.walk(cmd, cwd_rel or ".", root):
        if os.path.basename(words[0]) not in _NOT_THE_JOB and os.path.basename(words[0]) != "popd":
            return folder
    return cwd_rel


def lesson_pairs(rt: dict, session: str, root: str | None = None) -> list:
    """Failures this session that a different command of the same kind later fixed, not yet handled.
    Only failures that show the command itself was wrong count."""
    pairs = []
    for f in rt["failures"]:
        if f.get("session") != session or f.get("handled") or f.get("kind") not in WRONG_COMMAND:
            continue
        fdir = job_dir(f["cmd"], f.get("cwd"), root)
        for w in rt["successes"]:
            if w.get("session") != session or w.get("ts", "") < f.get("ts", "") or \
                    job_dir(w["cmd"], w.get("cwd"), root) != fdir:
                continue
            if _norm(w["cmd"]) == _norm(f["cmd"]):
                f["handled"] = "passed on retry"
                break
            if _ops_of(w["cmd"]) & _ops_of(f["cmd"]):
                pairs.append((f, w))
                break
    return pairs


# ---------- prompts ----------

_DECISION = re.compile(
    r"(?i)\b(always|never|don't|do not|dont|stop (?:using|doing|running)|from now on|going forward|in future|"
    r"until|we (?:agreed|decided|chose|use|are using|switched|moved|prefer|don't)|let's (?:not|always|keep|use|stick)|"
    r"remember|prefer|instead of|rather than|make sure|must(?:n't| not)?|no more|leave .{1,60} alone|"
    r"deprecated|don't touch|policy|convention|the rule is|no longer|anymore|is frozen|freeze)\b")
_CORRECTION = re.compile(r"(?i)\b(again|i told you|i said|you keep|keeps? (?:doing|running|using|breaking)|"
                         r"how many times|stop doing|as i said|we already)\b")
_ENDING = re.compile(r"(?i)\b(no longer applies|doesn't apply|not needed anymore|has shipped|shipped|is released|"
                     r"was released|is merged|got merged|forget (?:about|that)|lift(?:ed)? the|unfreeze|ignore that rule)\b")


def on_prompt(root: str, led: dict, rt: dict, prompt: str, prompt_id: str, session: str) -> list:
    ctx = []
    pid = prompt_id or "p-" + short_hash(session or "", prompt or "", now_iso())
    entry = {"id": pid, "session": session, "ts": now_iso(), "text": (prompt or "")[:2000]}
    decision = bool(_DECISION.search(prompt or ""))
    if decision:
        entry["capture"] = "pending"
    rt["prompts"].append(entry)
    if decision:
        ctx.append("never-say-it-twice: this message may state a lasting decision, rule or preference. If it does "
                   "(not a one-off request), record it before you finish: `nsit add \"<rule>\" --why \"<reason or "
                   "'not stated'>\" --quote \"<their exact words>\"` plus where it applies (--paths, --commands, "
                   "--tasks), what ends it (--until) and, for an explicit prohibition, --block-cmd/--block-path. "
                   "If it is a one-off, run `nsit skip --reason \"...\"`.")
    if _CORRECTION.search(prompt or ""):
        ctx.append("never-say-it-twice: the person may be pointing out a rule that was broken again. If so, record it "
                   "as an explicit block with their words (`nsit add ... --block-cmd`/`--block-path --quote ...`).")
    if _ENDING.search(prompt or "") and live_rules(led):
        ctx.append("never-say-it-twice: if this ends one of the kept rules, end it with `nsit retire <id> --reason "
                   "\"...\" --quote \"<their words>\"` (see `nsit list`).")
    words = set(_words(prompt))
    for r in live_rules(led):
        if r.get("conflicts_with"):
            continue
        tasks = (r.get("scope") or {}).get("tasks") or []
        if tasks and any(t in words or (" " in t and t in (prompt or "").lower()) for t in tasks):
            r["counts"]["applied"] = r["counts"].get("applied", 0) + 1
            ctx.append("never-say-it-twice, rule for this task: %s" % _rule_summary(r))
    return ctx


def pending_capture(rt: dict, session: str) -> dict | None:
    for p in reversed(rt.get("prompts") or []):
        if p.get("session") == session:
            return p if p.get("capture") == "pending" else None
    return None
