**Their words:**

Here's my judge. Check carefully:

[pasted: an outside judge's review of commit 615ca7f, about 40 lines: all six jobs implemented, fixes asked before submitting; a dummy .env PIN reached runtime state; a reworded quote counted as explicit and the git author used as speaker; a freeze extended v2 to v3 treated as a restatement; a mobile/CLAUDE.md prohibition enforced in api/; "No tests found" used as evidence for a blocking lesson and "10 passing" flagged as zero tests; a deleted stale line counted as repaired and a conflicting inferred rule rendered into CLAUDE.md; a learned block on `pytest` denying the working `pytest tests/current`; a hand-written .claude/rules/nsit-team.md deleted; a suggested release-scenario test]

**What I did:**

- Wrote a script that reproduced each finding on throwaway projects: all nine reproduced as described.
- Fixed them in the judge's order. Secrets: command output is no longer stored (a failure is a fixed category label), `VAR=value` values are removed from kept commands, a new SessionEnd hook drops the session's prompts and commands, short secret-named .env values and "the pin is 4821" are scrubbed, and internal ids are letters only. Then: only files with the plugin's marker count as generated; one verdict per command for record and message; zero tests is a failure; "10 passing" isn't zero; learned blocks only for wrong-command failures and only the narrowest form that doesn't match the working command; lessons scoped to their folder; quotes must be an unbroken part of this session's messages; speaker "not stated" instead of the git author; a changed end condition replaces; folder rules enforced only in their folder (following `cd`); a repair needs the replacement written; conflicting rules kept out of CLAUDE.md.
- Added 15 tests, including the judge's release scenario and its zero-tests twin. All 44 pass; the reproduction script now shows none of the nine; `./check` passes.
- Reran the five demo sessions with real Claude Code: same results as before, and the runtime held no prompts or commands afterwards.
- Updated README, DESIGN.md, the skill and the demo script. Committed and pushed.
- Started a helper agent to probe the fixes adversarially. It hasn't reported yet, so I don't know its results.

**Files changed:** `solution/lib/scrub.py`, `solution/lib/engine.py`, `solution/lib/hooks.py`, `solution/lib/matching.py`, `solution/lib/scan.py`, `solution/lib/render.py`, `solution/lib/store.py`, `solution/hooks/hooks.json`, `solution/skills/never-say-it-twice/SKILL.md`, `tests/test_plugin.py`, `README.md`, `DESIGN.md`, `demo/SCRIPT.md`, this entry.

**Where it stands:** not finished: the fixes are pushed; waiting for the helper agent's findings, which I'll check and fix if real.
