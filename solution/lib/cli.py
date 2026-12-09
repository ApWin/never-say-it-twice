"""`nsit`: the one command Claude (or the person) uses to change what the project keeps."""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import engine  # noqa: E402
import render  # noqa: E402
from store import LIVE, find_rule, load_ledger, project_root, transaction  # noqa: E402

ADD_HELP = """Record a lasting rule, decision or preference the person stated.

Examples:
  nsit add "Use pnpm, not npm, for installs and scripts" --why "the lockfile is pnpm's" \\
      --quote "we use pnpm here, npm breaks the lockfile" --block-cmd "npm install" --block-cmd "npm i"
  nsit add "Leave the checkout page alone" --why "the redesign rewrites it" \\
      --quote "leave that page alone until the redesign is merged" \\
      --block-path "app/checkout/**" --until merged:redesign
  nsit add "Run the e2e suite before pushing" --why "CI doesn't run it" --quote "..." --commands "git push"
  nsit add "Bump the changelog in release PRs" --why "..." --quote "..." --tasks release

--until takes merged:<branch>, tag:<pattern>, date:<YYYY-MM-DD>, exists:<path>, gone:<path>,
contains:<file>:<text>, or free text (kept, but then it can't end by itself).
"""


def _csv(values) -> list:
    out = []
    for v in values or []:
        out.extend(x.strip() for x in v.split(",") if x.strip())
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="nsit", description="never-say-it-twice: the project's kept rules.")
    sub = ap.add_subparsers(dest="cmd")

    a = sub.add_parser("add", help="record a rule the person stated", description=ADD_HELP,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("text", help="the rule, as one short instruction")
    a.add_argument("--why", default="", help="the reason, or 'not stated'")
    a.add_argument("--quote", default="", help="the person's exact words")
    a.add_argument("--who", default="", help="who decided it, if not the person you're talking to")
    a.add_argument("--key", default="", help="stable subject key, e.g. package-manager (same key + scope = replaces)")
    a.add_argument("--paths", action="append", help="globs where it applies (comma-separated or repeated)")
    a.add_argument("--commands", action="append", help="commands it must be checked before, e.g. 'git push'")
    a.add_argument("--tasks", action="append", help="task words it applies to, e.g. release")
    a.add_argument("--until", default="", help="what ends it")
    a.add_argument("--block-cmd", action="append", help="command form to block (explicit prohibitions only)")
    a.add_argument("--block-path", action="append", help="path glob to protect from edits")
    a.add_argument("--replaces", default="", help="id of the rule this one replaces")
    a.add_argument("--replaces-line", default="", help="FILE:LINE of a hand-written line this replaces in place")
    a.add_argument("--inferred", action="store_true", help="you inferred it; the person didn't say it")

    l = sub.add_parser("learn", help="keep a lesson from a failed command and the one that worked")
    l.add_argument("--failed", required=True)
    l.add_argument("--worked", required=True)
    l.add_argument("--lesson", required=True, help="how the project really works, as one instruction")
    l.add_argument("--why", default="")
    l.add_argument("--key", default="")

    d = sub.add_parser("dismiss", help="a failure that teaches nothing (f-...), or an outdated line the person says "
                                       "isn't needed (l-..., with --quote)")
    d.add_argument("failed")
    d.add_argument("--reason", default="")
    d.add_argument("--quote", default="", help="for an outdated line: the person's words saying it isn't needed")

    s = sub.add_parser("skip", help="the person's message held no lasting decision")
    s.add_argument("--reason", default="")

    r = sub.add_parser("retire", help="end a rule the person says no longer applies")
    r.add_argument("id")
    r.add_argument("--reason", default="")
    r.add_argument("--quote", default="", help="the person's words ending it")

    li = sub.add_parser("list", help="show kept rules")
    li.add_argument("--all", action="store_true")
    sh = sub.add_parser("show", help="show one rule in full")
    sh.add_argument("id")
    sub.add_parser("check", help="end rules whose condition is met, find stale lines, regenerate files")
    sub.add_parser("render", help="regenerate the instruction files from the ledger")

    args = ap.parse_args(argv)
    root = project_root()

    if args.cmd == "add":
        with transaction(root) as (led, rt):
            rule, msgs = engine.add_rule(
                root, led, rt, args.text, why=args.why, quote=args.quote, who=args.who, key=args.key,
                paths=_csv(args.paths), commands=_csv(args.commands), tasks=_csv(args.tasks),
                until_raw=args.until, block_cmds=args.block_cmd or [], block_paths=_csv(args.block_path),
                replaces=args.replaces, replaces_line=args.replaces_line, inferred=args.inferred)
            print("%s %s [%s, %s, %s] applies to: %s" % (
                "Kept" if rule["status"] == "active" else "Kept (%s)" % rule["status"], rule["id"], rule["evidence"],
                rule["enforcement"], rule["key"], render.scope_phrase(rule)))
            for m in msgs:
                print(m)
        return 0
    if args.cmd == "learn":
        with transaction(root) as (led, rt):
            _rule, msgs = engine.learn(root, led, rt, args.failed, args.worked, args.lesson, args.why, args.key)
            print("\n".join(msgs))
        return 0
    if args.cmd == "dismiss":
        with transaction(root) as (_led, rt):
            print(engine.dismiss(rt, args.failed, args.reason, args.quote, root))
        return 0
    if args.cmd == "skip":
        with transaction(root, render_after=False) as (_led, rt):
            print(engine.skip(rt, args.reason))
        return 0
    if args.cmd == "retire":
        with transaction(root) as (led, rt):
            out = engine.retire(root, led, rt, args.id, args.reason, args.quote)
            print(out)
        return 0 if not out.startswith("Refused") else 1
    if args.cmd == "check":
        with transaction(root) as (led, rt):
            report = engine.maintain(root, led, rt)
        print("\n".join(report) or "Nothing to report.")
        return 0
    if args.cmd == "render":
        with transaction(root) as (led, _rt):
            render.ensure_rendered(root, led)
        print("Regenerated.")
        return 0
    if args.cmd == "show":
        led = load_ledger(root)
        r = find_rule(led, args.id)
        if not r:
            print("No rule %s." % args.id)
            return 1
        print(render.decisions_md({"generation": led["generation"], "rules": [r]}).split("\n", 4)[-1])
        return 0
    if args.cmd == "list":
        led = load_ledger(root)
        shown = 0
        for r in led["rules"]:
            if args.all or r.get("status") in LIVE + ("candidate",):
                print("%s [%s/%s/%s] %s — applies to %s" % (
                    r["id"], r.get("status"), r.get("evidence"), r.get("enforcement"), r.get("text"),
                    render.scope_phrase(r)))
                shown += 1
        if not shown:
            print("No rules kept yet.")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
