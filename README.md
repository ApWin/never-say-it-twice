# never-say-it-twice

A Claude Code plugin that gives Claude a project memory that stays true. It keeps what you agree in passing, with who said it, when and why;
ends a rule by itself when its condition is met; brings a rule up only in the folder, command or task it belongs to;
turns a failed command into a lesson; replaces outdated lines instead of piling up contradictions;
and blocks a rule that keeps getting broken.

Plain Python 3 (standard library only) and git. **No network calls and no model calls** of its own: the judgement comes from the Claude
session you are already running, and every decision about what to keep, replace, end or block is made by deterministic code.

## Install

```
/plugin marketplace add ApWin/never-say-it-twice
/plugin install never-say-it-twice@never-say-it-twice
```

Or try it without installing: `claude --plugin-dir /full/path/to/this-repo/solution` (or `./try-plugin ~/some-project`).
Needs `python3` (3.8+) and `git` on the PATH: both come with Xcode's command-line tools on macOS and with any Linux distribution.

## Why it exists

Instruction files rot. In a study of Claude Code on real repositories with stale `CLAUDE.md`/`AGENTS.md` lines, agents worked around
the stale line and still fixed the bug, but **none of 732 runs repaired the instruction file**, so every later session paid the same
cost again (Mehtiyev et al., *When Instruction Files Go Stale*, arXiv 2611.09802). Left alone, Claude doesn't do the repair.
This plugin makes the repair, the capture and the enforcement happen, with code.

## The six jobs

Every failure the challenge names is a missing field on a loose line of text. The plugin keeps **records** instead
(rule, why, who, when, the person's exact words, where it applies, what ends it, how it's enforced, what it replaced):

| Job | How |
|---|---|
| **Remember what was agreed, and why** | A `UserPromptSubmit` hook spots a decision in passing and asks Claude to record it with `nsit add`, quoting the person. The quote must be an unbroken part of what the person typed this session (a reworded or reordered quote fails) and be about the rule ("thanks" isn't); without it the rule is only "inferred" and can never block. A block also needs words that rule something out ("never", "leave … alone"). The speaker is recorded only when named, otherwise "speaker not stated", never guessed from git. A `Stop` hook won't let the turn end (once) until the decision is recorded or explicitly skipped. |
| **Know when a rule stops applying** | Rules carry a checkable end: `merged:<branch>`, `tag:<pattern>`, `date:`, `exists:`/`gone:<path>`, `contains:<file>:<text>`. Checked at session start and again right before a matching action. A branch with no work of its own (created later, or reset to main) isn't mistaken for merged, and a merge of `build-fix` doesn't end `merged:ui`. An end that can't be checked keeps the rule in force, marked *unresolved*. Extending a rule's end (`tag:v2` to `tag:v3`) replaces it; it is not a restatement. At session start every path and command in backticks in the instruction files is checked (paths that git shows once existed; `npm run x`/`pnpm x`/`make x` against package.json and the Makefile); a moved path comes with its new location from git's rename history. |
| **Apply a rule only where it belongs** | Folder rules go to `.claude/rules/nsit-*.md` with `paths:` front matter, so Claude Code loads them only when Claude touches matching files. Command rules ("before `git push`…") pause that command once with the rule. Task rules ("in a release…") arrive only with a prompt about that task. Only truly project-wide rules go in `CLAUDE.md`. A prohibition written in `mobile/CLAUDE.md`, a rule given `--paths`, or a lesson learned in `web/` is enforced only for commands that run there (following `cd`, absolute `cd`, `pushd`/`popd` and `(subshells)`). |
| **Learn from what went wrong** | Failed and successful commands are recorded. A failure followed by a *different* command that works, in the same folder and session, for the same kind of job (test, build, install…), triggers a `Stop` reminder to keep the lesson with `nsit learn`. It is promoted only on that evidence; network blips and plain failing tests stay candidates, and a run that collected zero tests is a failure, never the fix. A lesson blocks only when the failure shows the command was wrong, and only the narrowest form that doesn't also match what worked (`pytest tests/legacy`, never `pytest`); otherwise it's a reminder. If the failing command is written in an instruction file, Claude is made to correct that line. |
| **Keep the instructions clean** | Every rule has a key. Same key and same scope replaces the old rule; restating is a no-op; a different scope (one package, one folder) lives alongside. A hand-written line that now contradicts a rule can be replaced in place (`--replaces-line CLAUDE.md:12`). Ended and replaced rules leave the loaded files; their history stays in `DECISIONS.md`. A rule that conflicts with a stronger one waits in `DECISIONS.md` for the person; it never sits in `CLAUDE.md` next to the rule it contradicts. A stale line counts as repaired only when a newly written line says the replacement; deleting it isn't enough. When nothing known replaces it (`npm run build` with no `build` script), Claude is shown the scripts that exist, and only a corrected line about the same thing that names something known to exist (a script in `package.json`, a Make target, a path, an installed program) counts: `TODO` doesn't. A deletion is left unresolved for the person, and the turn ends; the open item is raised again at every session start until a corrected line is written or the person dismisses it (`nsit dismiss l-xxxx --quote "<their words>"`). Adding the missing script also settles it. |
| **Stop a rule being broken again** | The person's explicit "never"/"leave … alone" with a precise command or path is blocked at once by a `PreToolUse` hook, with who, when, why and the quote in the reason. Prohibitions already written in `CLAUDE.md` ("Never run `npm install`", "use `pnpm`, not `npm`") are watched: the first violation is counted and pointed out, the second is blocked. If the line is removed the rule ends; if it comes back (a branch switch, a revert), the rule is watched again with its count restarted. Matching is by command words and resolved paths, not substrings (`echo "npm install"` is not a violation); deleting or moving a folder that holds a protected path (`rm -rf app`, `cd app && rm -rf checkout`) is a violation. Saying a rule again keeps its block; only the person's words ending it lift it. |

## What it writes, and where

All in the project, so a fresh checkout has it and the team shares it.

| Path | What | Loaded into Claude's context? |
|---|---|---|
| `.claude/nsit/ledger.json` | Source of truth: every rule with its evidence, status, scope, end, enforcement and history | No |
| `.claude/nsit/DECISIONS.md` | The same, readable: who agreed what, when, why, where it applies, what ended or replaced it | No |
| `CLAUDE.md`, between `never-say-it-twice:begin`/`end` markers | Active project-wide rules, one line each with why, who, when and end | Yes, every session |
| `.claude/rules/nsit-*.md` (with the plugin's marker line) | Active rules for specific paths, with `paths:` front matter | Only when Claude works on matching files |
| A hand-written line you asked to replace | The new rule, tagged `[nsit:r-0007]`, in place of the old line | Yes, where it was |
| `.claude/nsit/runtime/` (git-ignored) | The current session's prompts (to check quotes) and commands (to pair a failure with its fix), failures as a fixed category label, never their output; processed event ids. Dropped when the session ends | No |

Everything else in your instruction files is yours: the plugin never rewrites it. A file counts as generated only if it carries the
plugin's marker line, so your own `.claude/rules/nsit-team.md` is never rewritten or deleted. Claude may correct a stale line you wrote, because a
hook asked it to; you see that as a normal edit.

A line looks like this:

```
- Run tests with pnpm test, not npm test. Why: scripts/require-pnpm.js makes the test script exit 1 unless it runs under pnpm. (learned from a failed command, 2026-12-09; enforced: hook blocks `npm test`) [nsit:r-0001]
```

## How it decides (the model proposes, code decides)

- **Evidence**: `explicit` (the person's words, quote verified), `doc` (written in an instruction file), `observed` (a failure and a working alternative were both seen), `inferred` (Claude's guess). Text in the plugin's own generated files never counts as evidence, so it can't corroborate itself.
- **Status**: `candidate`, `active`, `unresolved`, `expired`, `superseded`. **Enforcement**: `remind` or `block`. These are separate, so "not sure" never silently means "gone", and only explicit or observed rules can block.
- **Replacing**: same key + same scope + at least equal authority (explicit 3 > doc = observed 2 > inferred 1). Lower authority is kept as an unresolved conflict; the person's rule stands.
- **Every event is processed once** (tool call ids, prompt ids), so a retried hook can't double-count a violation into a block.
- **Writes are recoverable**: a file lock, write-to-temp-then-rename, a schema version, and generated files are pure functions of the ledger, re-rendered on every change and at session start.
- **Forced steps are bounded**: the `Stop` hook asks once, then checks the result; what's still undone is reported as unresolved and the turn ends.
- **Claude can't lift a block itself**: `nsit retire` on a rule the person set needs the person's own words.

## Secrets

The plugin keeps as little as it can: **command output is never stored** (a failure is kept as a fixed label such as "command not
found" or "no tests ran"), commands are kept with `VAR=value` values removed, and a session's prompts and commands are dropped when
the session ends. What is written still passes one scrubber: known key formats (Anthropic, OpenAI, GitHub, GitLab, npm, PyPI, Hugging Face, AWS,
Slack, Google, Stripe, SendGrid, Shopify, DigitalOcean), JWTs, private keys, `NAME=value` and `--flag value` where the name says
secret (password, PIN, OTP, token, key, cookie, DSN…), password flags (`mysql -p…`, `docker login -p`, `sshpass -p`, `curl -u
user:pass`), passwords in URLs, auth and cookie headers, "the staging password is …" or "the 2FA code is …" in prose, card numbers,
SSNs, IBANs, long random strings, and **literal values from the project's `.env*` and `.envrc` files** up to 7 folders deep: any
length for a secret-named variable (`SERVICE_PIN=4821`), 6 characters or more otherwise. It scrubs only what the plugin writes; your
own lines in `CLAUDE.md` are never rewritten. Session, tool and prompt ids are stored as short letter-only fingerprints, so a numeric
PIN can't appear inside one by chance. Tests write a 4-digit PIN and many other dummy secrets through prompts, failures, piped
output, commands, lessons, `--why`/`--who` and rules, then read every file the plugin wrote.

## The `nsit` command

Claude runs it (the plugin's `bin/` is on the Bash PATH); you can too.

```
nsit add "<rule>" --why "..." --quote "<their exact words>" [--key k] [--paths glob] [--commands "git push"] [--tasks release]
         [--until merged:<branch>|tag:<pattern>|date:YYYY-MM-DD|exists:<path>|gone:<path>|contains:<file>:<text>]
         [--block-cmd "<command>"] [--block-path "<glob>"] [--replaces r-0003] [--replaces-line FILE:LINE] [--who "..."]
nsit learn --failed f-xxxx --worked s-xxxx --lesson "..." --why "..."
nsit dismiss f-xxxx --reason "..."     nsit skip --reason "..."      nsit retire r-0003 --reason "..." --quote "..."
nsit dismiss l-xxxx --quote "..."      (an out-of-date line the person says isn't needed)
nsit list [--all]   nsit show r-0003   nsit check   nsit render
```

**One permission note**: the plugin's `PreToolUse` hook approves a plain `nsit …` call by itself, so recording works in
non-interactive runs. Only that exact shape is approved: one command, no `;`/`&&`/`|`, no redirects, no `$(…)` or backticks outside
single quotes. Anything else goes through your normal permission settings. `nsit` writes only the files in the table above.

## Hooks

| Event | What it does |
|---|---|
| `SessionStart` | Ends rules whose condition is met, adopts prohibitions written in instruction files, corrects moved paths in kept rules, finds stale lines, regenerates files, and tells Claude in a few lines what changed and how to record rules |
| `UserPromptSubmit` | Records the prompt (for quote checks), flags a possible decision, a correction ("again", "I told you") or an ending ("shipped", "no longer applies"), and brings in task rules |
| `PreToolUse` (Bash, Edit, Write, MultiEdit, NotebookEdit) | Checks the rules the action depends on: ends them if their condition is now met, blocks, counts violations, pauses before moment rules, protects the plugin's own files |
| `PostToolUse` / `PostToolUseFailure` (Bash) | Gives each finished command one verdict, used for both the record and the message: success, or a failure with its category. A piped command whose output shows it failed (`pnpm test 2>&1 \| tail` printing `ELIFECYCLE`) is a failure of the command before the pipe; a test run that ran zero tests is a failure |
| `Stop` | Once per item: an unrecorded decision, an unlearned fix, a stale line still in place. Then verifies (a repaired line must now say the replacement) and reports what's left |
| `SessionEnd` | Drops the session's prompts and commands from the runtime folder |

All hooks fail open: an internal error is logged (scrubbed) to `.claude/nsit/runtime/errors.log` and Claude carries on.

## Tested

- `python3 -m unittest discover -s tests -v`: 69 acceptance tests that drive the hooks with the JSON Claude Code sends,
  including: one decision in passing kept with who/when/why; a freeze that ends when its branch merges (and not before);
  an uncheckable end that keeps the restriction; a moved folder and a missing script flagged with the repair forced once;
  path, command and task scoping; a wrong command learned and blocked with the alternative; an unrelated success, a failing test run
  and a network blip *not* learned; a failure hidden by `| tail` still caught; zero-test runs flagged; a changed convention replacing the old line; restating as a no-op;
  in-place replacement of a hand-written line; a written prohibition escalating to a block on the second violation;
  the same event counted once; explicit prohibitions blocked at once; Claude unable to lift a block itself;
  no secret kept anywhere; eight concurrent writes with none lost; an interrupted write repaired; the person's own text untouched.
  After an outside review, also: a reworded quote refused; no speaker guessed; an extended freeze replacing the old end; a folder's
  written rule kept out of its sibling; a "no tests found" run never used as the fix and "10 passing" not called zero; a learned
  block that never blocks the working command; a deleted stale line not counted as repaired; a conflicting rule kept out of
  `CLAUDE.md`; a hand-written `nsit-team.md` left alone; a short `.env` PIN absent from every file the plugin wrote; and the
  release scenario end to end (old test path fails, new path runs 3 tests, lesson kept narrowly, line corrected in place, next
  session runs the new command) plus its zero-tests twin, where nothing may be learned.
  After a second, adversarial review of those fixes: a quote that isn't about the rule, a bare command as a "prohibition", and
  "thanks" lifting a block all refused; Claude unable to retire a rule with any fragment of a message; restating without the block
  keeps it; a branch created later or reset to main not counted as merged, nor a merge of a different branch; folder deletes and
  moves (`rm -rf app`, `git rm -r`, `mv`, `cd app && rm -rf checkout`, absolute `cd`) caught; written `generated/` and `.env`
  prohibitions matched; `pushd`/`popd` and subshells followed; a lesson learned after `cd api` kept to `api`; zero tests recognised
  for nine more runners and not claimed when some package ran tests; the person's text never rewritten; many secret shapes absent.
  After a third look: a line naming a missing script, deleted with no known replacement, left unresolved (the turn still ends);
  an unrelated new line or a correction to another missing script not accepted; a correction to an existing script, or adding
  the missing script, accepted.
  After a fourth look: a written rule removed and restored is watched again, first violation pointed out and the second
  blocked; `TODO`, `FIXME` and `<command>` not accepted as a correction, a Make target that exists accepted; an open line fix
  carried into the next sessions until a corrected line appears or the person (not Claude) dismisses it.
- Real Claude Code sessions (`claude -p` with only this plugin loaded, as in `try-plugin`) on small demo projects, including the
  five-session story in `demo/SCRIPT.md`:
  a decision in passing was kept with who/why/end and blocks; the next session followed it and refused the frozen file, citing
  who and why; after the branch merged, the next session found the freeze ended, edited the file and corrected a moved path in
  `CLAUDE.md`; `pnpm test` (watch mode) failed, `pnpm test:ci` worked, the lesson was kept and the `CLAUDE.md` line that taught the
  wrong command was corrected in place in the same turn; the next session went straight to `pnpm test:ci` with no failed command.
  Rerun from a fresh demo project after each round of review fixes.

## Limits

- Deciding *whether* a remark is a lasting decision, and its key and scope, is Claude's judgement; the plugin checks the evidence and
  the write rules, not the meaning. Two rules about the same subject under different keys are not detected as a conflict.
- Only explicit prohibitions with a precise command form or path glob are blocked. "Avoid architectural shortcuts" stays a reminder.
- Shell writes to a protected path are caught for `rm`, `mv`, `cp`/`ln`/`rsync` (destination), `tee`, `touch`, `shred`, `sed -i`,
  `>`/`>>` and `git rm/mv/checkout/restore/clean`, following `cd`; not every possible program, and not a path built at run time.
- `merged:<branch>` is recognised for merge commits and merged branch tips. A fast-forward or squash merge looks like any other
  commit on main, so such a rule stays in force until the person ends it.
- The scrubber recognises secrets by name, format and the project's `.env` files. A secret with no telltale shape, said in passing
  without a word like "password" or "code", can't be told from ordinary text; prompts are dropped when the session ends regardless.
- End conditions are what git and the file system can show; "when the client signs off" stays unresolved until the person ends it.

## Repository layout

```
solution/                 the plugin
  .claude-plugin/         manifest
  hooks/hooks.json        hook registrations
  bin/nsit                the command Claude uses
  lib/                    engine.py (write rules, lessons, checks), store.py (ledger, lock, atomic writes),
                          render.py (generated files), scan.py (stale lines, written prohibitions),
                          conditions.py (end conditions), matching.py (command and path matching),
                          scrub.py (secrets), hooks.py, cli.py
  skills/never-say-it-twice/SKILL.md   how Claude turns what you said into a record
tests/test_plugin.py      acceptance tests
demo/setup.sh, SCRIPT.md  a resettable demo project and the video script (five sessions, all six jobs)
DESIGN.md                 the design and the research it leans on
.worklog/                 the build log, kept by Claude
.claude/settings.json     the Claude Code configuration this was built with
```

## Research it leans on

Mehtiyev et al., *When Instruction Files Go Stale* (arXiv 2611.09802) · Islam et al., *LEDGER* (arXiv 2611.20927) ·
Peng et al., *StateWise* (arXiv 2610.05241) · Chao et al., *STALE* (arXiv 2605.06527) ·
Gloaguen et al., *Evaluating AGENTS.md* (arXiv 2602.11988) · Zhang et al., *ACE* (arXiv 2510.04618). See `DESIGN.md`.
