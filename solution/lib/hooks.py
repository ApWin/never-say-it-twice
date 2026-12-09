"""Hook entry point: `python3 hooks.py <event>` with the hook's JSON on stdin.

Hooks fail open: if anything goes wrong inside the plugin, the error is logged (scrubbed) to
.claude/nsit/runtime/errors.log and Claude carries on as if the plugin weren't there.
"""
from __future__ import annotations

import json
import os
import re
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import engine  # noqa: E402
from scrub import scrub  # noqa: E402
from store import live_rules, project_root, runtime_dir, seen_before, short_hash, transaction  # noqa: E402

CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "nsit")


def _out(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj))


def _ctx(event: str, lines: list) -> None:
    if lines:
        _out({"hookSpecificOutput": {"hookEventName": event, "additionalContext": "\n".join(lines)[:9000]}})


def session_start(root: str, inp: dict) -> None:
    with transaction(root) as (led, rt):
        engine.forget_sessions(rt, keep=inp.get("session_id") or None)
        report = engine.maintain(root, led, rt)
        n = len([r for r in live_rules(led) if r.get("evidence") != "doc"])
    lines = [
        "never-say-it-twice keeps this project's rules (%d kept; `nsit list` shows them, `nsit add --help` explains "
        "options; if `nsit` isn't found use `%s`). Put nsit arguments in single quotes." % (n, CLI),
        "- When the person states a lasting decision, rule, preference or prohibition (not a one-off request), record "
        "it before you finish: `nsit add \"<rule>\" --why \"<reason or 'not stated'>\" --quote \"<their exact words>\"` "
        "with where it applies (--paths <glob> | --commands \"<cmd>\" | --tasks <word>), what ends it "
        "(--until merged:<branch> | tag:<v*> | date:<YYYY-MM-DD>), and for an explicit \"never\"/\"don't\": "
        "--block-cmd \"<command>\" or --block-path \"<glob>\". A changed rule: record the new one with the same --key; "
        "the old one is replaced.",
        "- Rules for specific folders load when you open files there; rules for commands and tasks arrive from hooks.",
    ]
    if report:
        lines.append("Since last time:")
        lines += ["- " + x for x in report[:12]]
        if any(x.startswith("Stale line") for x in report):
            lines.append("Correct the stale lines above in this session (fix the line rather than deleting it).")
    _ctx("SessionStart", lines)


def session_end(root: str, inp: dict) -> None:
    """The session's prompts and commands are not kept once it ends."""
    with transaction(root, render_after=False) as (_led, rt):
        engine.forget_sessions(rt, drop=inp.get("session_id") or "")


def user_prompt(root: str, inp: dict) -> None:
    with transaction(root, render_after=False) as (led, rt):
        ctx = engine.on_prompt(root, led, rt, inp.get("prompt") or "", inp.get("prompt_id") or "",
                               inp.get("session_id") or "")
    _ctx("UserPromptSubmit", ctx)


def pre_tool(root: str, inp: dict) -> None:
    with transaction(root) as (led, rt):
        deny, ctx, own = engine.pre_tool(root, led, rt, inp.get("tool_name") or "", inp.get("tool_input") or {},
                                    inp.get("tool_use_id"), inp.get("cwd") or root, inp.get("session_id"))
    if own:
        _out({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                     "permissionDecisionReason": "never-say-it-twice's own nsit command"}})
        return
    if deny:
        out = {"hookEventName": "PreToolUse", "permissionDecision": "deny",
               "permissionDecisionReason": "\n".join(deny)[:9000]}
        if ctx:
            out["additionalContext"] = "\n".join(ctx)[:4000]
        _out({"hookSpecificOutput": out})
    else:
        _ctx("PreToolUse", ctx)


def _response_text(resp) -> str:
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        return "\n".join(v for v in resp.values() if isinstance(v, str))
    return json.dumps(resp)[:20000] if resp is not None else ""


def post_tool(root: str, inp: dict) -> None:
    if inp.get("tool_name") != "Bash":
        return
    cmd = (inp.get("tool_input") or {}).get("command") or ""
    if not cmd.strip() or cmd.strip().startswith("nsit"):
        return
    output = _response_text(inp.get("tool_response"))
    o = engine.outcome(cmd, output, exited_nonzero=False)
    with transaction(root, render_after=False) as (_led, rt):
        if seen_before(rt, "post:" + str(inp.get("tool_use_id"))):
            return
        if o["result"] == "failed":
            item = engine.record_failure(root, rt, inp.get("tool_use_id"), o, inp.get("cwd") or root,
                                         inp.get("session_id") or "")
        else:
            engine.record_success(root, rt, inp.get("tool_use_id"), cmd, inp.get("cwd") or root,
                                  inp.get("session_id") or "")
    _ctx("PostToolUse", _outcome_notes(cmd, o, item if o["result"] == "failed" else None))


def _outcome_notes(cmd: str, o: dict, item: dict | None) -> list:
    """What Claude is told comes from the same verdict as what was recorded."""
    notes = []
    if item and o["kind"] == "no-tests":
        notes.append("never-say-it-twice: `%s` ran zero tests, so it is not a pass (noted as failure %s). Check the "
                     "test path or command (an instruction may point to a folder that moved)." % (o["cmd"], item["id"]))
    elif item and o["masked"]:
        notes.append("never-say-it-twice: `%s` failed (%s); the pipe only hid its exit status (noted as %s). Don't "
                     "treat this as a pass." % (o["cmd"], o["signal"], item["id"]))
    elif item and o["kind"] in engine.WRONG_COMMAND:
        notes.append("never-say-it-twice noted failure %s (`%s`: %s). If another command works instead, the lesson "
                     "will be kept so the next session doesn't repeat this." % (
                         item["id"], engine.matching.head_of(o["cmd"]), o["signal"]))
    elif not item and engine.is_test_command(cmd) and engine.re.search(r"\|\s*(tail|head)\b", cmd) \
            and "pipefail" not in cmd:
        notes.append("never-say-it-twice: the test output is piped through tail/head, which hides the exit status. "
                     "Read the summary line before treating this as a pass.")
    return notes


def post_failure(root: str, inp: dict) -> None:
    if inp.get("tool_name") != "Bash" or inp.get("is_interrupt"):
        return
    cmd = (inp.get("tool_input") or {}).get("command") or ""
    if not cmd.strip() or cmd.strip().startswith("nsit"):
        return
    o = engine.outcome(cmd, str(inp.get("error") or ""), exited_nonzero=True)
    with transaction(root, render_after=False) as (_led, rt):
        if seen_before(rt, "fail:" + str(inp.get("tool_use_id"))):
            return
        item = engine.record_failure(root, rt, inp.get("tool_use_id"), o, inp.get("cwd") or root,
                                     inp.get("session_id") or "")
    _ctx("PostToolUseFailure", _outcome_notes(cmd, o, item))


def stop(root: str, inp: dict) -> None:
    session = inp.get("session_id") or ""
    with transaction(root) as (led, rt):
        if inp.get("stop_hook_active"):
            # One attempt only: check what was asked, report what is left, let the turn end.
            left = []
            for key in list(rt.get("asked") or []):
                if key.startswith("capture:"):
                    p = next((x for x in rt["prompts"] if "capture:" + x["id"] == key), None)
                    if p and p.get("capture") == "pending":
                        p["capture"] = "unresolved: not recorded after one reminder"
                        left.append("a decision in the person's message was not recorded")
                elif key.startswith("lesson:"):
                    f = next((x for x in rt["failures"] if "lesson:" + x["id"] == key), None)
                    if f and not f.get("handled"):
                        f["handled"] = "unresolved: no lesson recorded after one reminder"
                        left.append("failure %s has no lesson" % f["id"])
                elif key.startswith(("repair:", "stale:")):
                    item = next((x for x in rt["repairs"] + rt["stale"] if x.get("key") == key), None)
                    state = _repair_state(root, item) if item else None
                    if state == "done":
                        item["done"] = True
                    elif item:
                        item["unresolved"] = True
                        left.append("%s:%d %s" % (item["file"], item["line"], state))
            rt["asked"] = []
            note = {"systemMessage": "never-say-it-twice: left unresolved: " + "; ".join(left)} if left else {}
            # A line flagged during this turn (a lesson just kept names the line that teaches the failing command)
            # hasn't been asked yet: ask it once now. Every item is asked at most once, so this can't loop.
            keys, asks = _repair_asks(root, rt)
            if asks:
                rt["prompted"].extend(keys)
                rt["asked"] = keys
                note.update(decision="block", reason="never-say-it-twice, before you finish:\n- " + "\n- ".join(asks))
            if note:
                _out(note)
            return
        asks, keys = [], []
        p = engine.pending_capture(rt, session)
        if p and "capture:" + p["id"] not in rt["prompted"]:
            keys.append("capture:" + p["id"])
            asks.append("The person's last message may state a lasting decision and nothing was recorded. Record it "
                        "with `nsit add \"<rule>\" --why ... --quote \"<their exact words>\"` (plus --paths/--commands/"
                        "--tasks, --until, --block-cmd/--block-path as they apply), or run `nsit skip --reason \"...\"` "
                        "if it was a one-off.")
        for f, w in engine.lesson_pairs(rt, session, root):
            k = "lesson:" + f["id"]
            if k in rt["prompted"]:
                continue
            keys.append(k)
            asks.append("`%s` failed (%s) and then `%s` worked. If that shows how this project really works, keep it: "
                        "`nsit learn --failed %s --worked %s --lesson \"<how it works, as one instruction>\" --why "
                        "\"...\"`. If it was a fluke or a different job, run `nsit dismiss %s --reason \"...\"`." % (
                            f["cmd"], f.get("signal") or "failed", w["cmd"], f["id"], w["id"], f["id"]))
        k2, a2 = _repair_asks(root, rt)
        keys, asks = keys + k2, asks + a2
        if not asks:
            return
        rt["prompted"].extend(keys)
        rt["asked"] = keys
    _out({"decision": "block", "reason": "never-say-it-twice, before you finish:\n- " + "\n- ".join(asks)})


def _repair_asks(root: str, rt: dict) -> tuple:
    """Outdated instruction lines not yet asked about: (keys, asks)."""
    keys, asks = [], []
    for item in (rt.get("repairs") or []) + (rt.get("stale") or []):
        k = item.get("key")
        if not k or k in rt["prompted"] or item.get("done") or item.get("unresolved"):
            continue
        if _repair_state(root, item) == "done":
            item["done"] = True
            continue
        keys.append(k)
        want = item.get("suggestion") or item.get("expect")
        fix = " Correct it to use `%s`." % want if want else \
            " Correct it to what works now; if you can't tell what replaces it, ask the person."
        asks.append("%s:%d is out of date: %s.%s Fix the line in place now (don't add a second, contradicting line; "
                    "don't just delete it)." % (
                        item["file"], item["line"], item["problem"], fix))
    return keys, asks


def _repair_state(root: str, item: dict) -> str:
    """"done" only when the outdated line is gone AND, where the replacement is known, the file now says it.
    Deleting the line without the replacement is not a repair: the policy it carried would be lost."""
    from scan import BLOCK_BEGIN, BLOCK_END

    try:
        with open(os.path.join(root, item["file"]), encoding="utf-8", errors="ignore") as fh:
            lines = fh.read().split("\n")
    except OSError:
        return "is missing (the file was removed)"
    mine, in_block = [], False
    for ln in lines:  # the person's part of the file, plus lines corrected in place; not the generated block
        st = ln.strip()
        if st.startswith(BLOCK_BEGIN):
            in_block = True
        elif st.startswith(BLOCK_END):
            in_block = False
        elif not in_block:
            mine.append(st)
    import scan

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
        ref_words = engine._content(item.get("ref") or "")
        topic = engine._content(item.get("text") or "") - ref_words
        for ln in fresh:
            if (not topic or topic & engine._content(ln)) and scan.line_checks_out(root, item["file"], ln):
                return "done"
        return ("was removed, and no corrected line says what replaces `%s` (nothing known does); check it with the "
                "person" % item["ref"])
    if item.get("kind") == "command" or item.get("expect"):
        ok = any(engine.matching.command_in_line(want, ln) for ln in fresh)
    else:
        ok = any(re.search(r"(?<![\w./-])%s(?![\w.-])" % re.escape(want.rstrip("/")), ln) for ln in fresh)
    return "done" if ok else "was removed but no corrected line says `%s` instead" % want


def _fingerprint_ids(inp: dict, root: str) -> None:
    """Session, tool and prompt ids are long random strings the scrubber would (rightly) treat as secrets.
    Keep short stable fingerprints instead, and never keep the absolute project path or home folder."""
    for key, prefix in (("session_id", "s"), ("tool_use_id", "t"), ("prompt_id", "p")):
        if inp.get(key):
            inp[key] = prefix + short_hash(str(inp[key]), n=12)
    if isinstance(inp.get("error"), str):
        inp["error"] = inp["error"].replace(root, "<project>").replace(os.path.expanduser("~"), "~")


HANDLERS = {
    "session-start": session_start,
    "session-end": session_end,
    "prompt": user_prompt,
    "pre-tool": pre_tool,
    "post-tool": post_tool,
    "post-failure": post_failure,
    "stop": stop,
}


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    raw = sys.stdin.read()
    root = None
    try:
        inp = json.loads(raw or "{}")
        root = project_root() if os.environ.get("CLAUDE_PROJECT_DIR") else project_root(inp.get("cwd"))
        _fingerprint_ids(inp, root)
        handler = HANDLERS.get(event)
        if handler:
            handler(root, inp)
    except Exception:  # fail open, but leave a trace
        try:
            if root:
                os.makedirs(runtime_dir(root), exist_ok=True)
                with open(os.path.join(runtime_dir(root), "errors.log"), "a", encoding="utf-8") as fh:
                    fh.write(scrub("[%s] %s\n" % (event, traceback.format_exc()), root))
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
