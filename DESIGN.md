# Design: never-say-it-twice

The plugin keeps a project's rules as **records with evidence and conditions**, not as loose lines of text.
Every failure the challenge names is a missing field on a line of `CLAUDE.md`:

| Failure | Missing field | Job |
|---|---|---|
| A decision gets overridden because nobody knows why | `why`, `who`, `when`, `quote` | Remember |
| A one-day remark becomes a permanent order | `until` (a checkable end condition) | Expire |
| A line goes stale when the code moves | `anchors` (paths and commands it names) | Stale |
| A rule sits where Claude never looks at the right moment | `scope` (paths, commands, tasks) | Scope |
| The same command fails again next session | `source: observed` + the command that worked | Learn |
| A new line contradicts an old one | `key` + `supersedes` | Clean |
| The rule gets broken anyway | `enforcement` + `violations` | Block |

## Where things live (in the project, so a fresh checkout has them)

| Path | What | Loaded into Claude's context? |
|---|---|---|
| `.claude/nsit/ledger.json` | Source of truth: every rule, its evidence, status and history | No |
| `.claude/nsit/DECISIONS.md` | Human-readable log of every rule ever kept, with history | No |
| `CLAUDE.md` (managed block only) | Active project-wide rules, one line each, with why / who / when | Yes, every session |
| `.claude/rules/nsit-*.md` | Active rules scoped to paths, with `paths:` front matter | Only when Claude touches a matching file |
| `.claude/nsit/runtime/` (git-ignored) | This session's prompts (for quote checks) and commands (for lessons), each failure as a fixed category label, never its output; processed event ids. A session's prompts and commands are dropped when it ends | No |

Command- and task-scoped rules are not written into any loaded file. Hooks inject them at the moment they apply.
Everything outside the managed block and the plugin's generated files is the person's and is never rewritten by the plugin.
A generated file is one that carries the plugin's marker line: a hand-written `.claude/rules/nsit-team.md` is the person's.

## Record fields

`id, key, text, why, who, when, commit, quote, source{kind, ref}, evidence, status, enforcement, scope{paths, commands, tasks}, until, check, anchors, supersedes, superseded_by, ended{at, reason}, counts{applied, violations, blocked}, seen_events`

Three independent axes (so "uncertain" never silently means "gone"):

- **evidence**: `explicit` (the person said it), `doc` (a hand-written instruction file says it), `observed` (a failure and a working alternative were both seen), `inferred` (Claude's guess).
- **status**: `candidate`, `active`, `unresolved`, `expired`, `superseded`.
- **enforcement**: `remind` or `block`.

An explicit rule whose end condition can't be checked stays enforced, marked unresolved. An inferred rule never blocks.

## Write rules (deterministic; the model only proposes)

1. **Grounding.** An `explicit` record needs the person's exact words: the quote must be an unbroken part of one of their messages this session (case and punctuation aside). Swapping two words ("integer dollars, never cents" for "integer cents, never dollars") fails, though every word is there. If it isn't there, the record is downgraded to `inferred`. Text from plugin-owned files never counts as evidence, so the plugin can't corroborate itself. The speaker is recorded only when named (`--who`); otherwise "speaker not stated", never the git author.
2. **Restate is a no-op.** Same key, same scope, same text, same end condition and same enforcement: add provenance, change nothing else. A freeze extended from `tag:v2` to `tag:v3` is a new decision and replaces the old one.
3. **Supersede only on a real match.** Same key **and** same scope **and** at least equal authority (`explicit` 3 > `doc` = `observed` 2 > `inferred` 1). Different scope: both rules live, each where it applies. Lower authority: kept as `unresolved` conflict, old rule untouched; a conflicting rule is listed in `DECISIONS.md` but never given to Claude as an instruction or acted on until the person decides.
4. **Idempotent events.** Every hook event has a stable id (`tool_use_id`, prompt hash). An id is processed once: no double counts, no double supersedes, no repeated repair requests.
5. **Recoverable writes.** Schema version, file lock, write-to-temp-then-rename, and a generation number stamped into every generated file. Any mismatch is repaired by regenerating plugin-owned content only.
6. **No secrets.** Command output is never stored: a failure is kept as a fixed label ("command not found", "no tests ran", ...). Commands are kept with `VAR=value` values removed, and a session's prompts and commands are dropped when it ends. One scrubber still runs on every string before any write: known key formats, `key=value` and `--flag value` secrets (PIN, OTP and passcode included), "the pin is 4821" in prose, URLs with passwords, bearer tokens, JWTs, private keys, long random strings, and literal values from the project's `.env*` files (any length for secret-named variables). Internal ids are letters only, so a numeric PIN never appears inside one by chance.

## Learning from failures

A failed command followed by a **different** command that succeeds creates a **candidate**, not a rule.
It is promoted only if both ran in the same folder, in the right order, in the same session, and look like the same operation
(same verb: test, build, install, lint, run, migrate, ...). Network and timeout failures are ignored, and so are failing tests.
Each finished command gets one verdict, used both for what is recorded and for what Claude is told: a test command that ran zero
tests is a failure, never the fix; a pipe that hid a failure is a failure of the command before the pipe.
A promoted lesson blocks only when the failure shows the command itself was wrong (not found, unknown script, another tool required,
needs a terminal, no tests ran, missing path), and it blocks the narrowest form of the failed command that does not match the working
one (`pytest tests/legacy`, never `pytest`). Otherwise it is a reminder. A lesson learned in a folder applies in that folder.
If the failing command is written in an instruction file, that line must be corrected, not deleted.

## Ending and staleness

End conditions the script can check: `merged:<branch>`, `tag:<pattern>`, `date:<YYYY-MM-DD>`, `exists:<path>`, `gone:<path>`, `contains:<file>:<text>`.
Anything else is kept as text and the rule stays `unresolved` (still enforced if explicit).
At session start and before a matching action, conditions are checked and met ones end the rule, with the reason recorded.

Instruction files are scanned for paths and commands in backticks. A path that no longer exists is looked up in git's rename history;
a `npm run x` / `make x` whose script or target is gone is flagged. Plugin-owned rules are repaired automatically when the rename is unambiguous;
hand-written lines are reported to Claude, and the stop gate checks once that they were corrected: the outdated line must be gone
**and** the file must now say the replacement (the new path, or the command that works). Deleting the line is not a repair.

## Enforcement

- The person says "never X" and X is precise (a command form or a path): **block now**.
- A hand-written prohibition in `CLAUDE.md` with a precise command or path: watched. The first violation is counted and pointed out; the second is **blocked**. A prohibition written in `mobile/CLAUDE.md` (or a rules file with `paths:`) applies only there: a command is checked in the folder it runs in, following `cd`.
- An observed lesson: block the exact failing form, with the alternative.
- Inferred rules: reminders only.

Matching is by tokens, not substrings: commands are split on `&&`, `||`, `;`, `|`, env assignments are dropped, and the leading words must match.
Paths are resolved against the project root before glob matching.

## Forcing the write to happen (bounded)

The `Stop` hook blocks the end of a turn **once** when: a decision was spoken but not recorded or skipped; a failure and a different success were seen but not learned or dismissed;
or a stale line that was reported still exists. After one attempt it checks the result and lets the turn end, leaving anything unfixed as `unresolved`.

## Evidence this design leans on

- Mehtiyev et al., *When Instruction Files Go Stale* (arXiv 2611.09802): agents work around stale lines but never repair them; correcting beats deleting.
- Islam et al., *LEDGER* (arXiv 2611.20927): the model proposes, fixed rules decide; grounding and trust levels.
- Peng et al., *StateWise* (arXiv 2610.05241): check the records an action depends on before acting.
- Chao et al., *STALE* (arXiv 2605.06527): keep superseded facts out of what the agent reads; an explicit unknown state.
- Gloaguen et al., *Evaluating AGENTS.md* (arXiv 2602.11988): extra context costs; write only what the code doesn't already say.
- Zhang et al., *ACE* (arXiv 2510.04618): itemised entries with ids and counters, edited locally.
