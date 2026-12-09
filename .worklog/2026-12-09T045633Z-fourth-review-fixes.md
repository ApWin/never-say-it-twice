# Fourth review: restored rules, real replacements, open fixes kept

**Their words:**
Yes, fix all three

**What I did:**
- **A restored line brings its rule back.** When a written prohibition's line comes back after being removed (a branch switch, a revert), its rule is active again. The violation count restarts and the rule goes back to warning first: the first `npm install` is pointed out and the second is blocked. The plugin now remembers that the line went missing, so it can tell when the line returns.
- **A corrected line must name something that exists.** Only a line naming something known to exist now counts as the fix: a package.json script, a Make target, a path in the project or an installed program. `TODO`, `FIXME` and `<command>` no longer pass.
- **An open fix is carried into later sessions.** A deleted line with no working replacement now stays open across sessions and is raised at every session start. It closes when a corrected line appears or when the person dismisses it with `nsit dismiss l-xxxx --quote "<their words>"`. Claude can't dismiss it without the person's words. I moved the repair check from hooks.py into engine.py so session start can use it.
- **Tests:** I added six tests (69 now) and all pass. All three sets of earlier reproductions come out fixed, including my script for these three findings, and `./check` passes.
- **Rehearsal:** I ran the five-session demo with real Claude in the background and it went as scripted. Session 4 learned `pnpm test:ci` and corrected the `CLAUDE.md` line in the same turn. Session 5 went straight to `pnpm test:ci`.
- **Docs:** I updated the README, DESIGN and the skill.
- **Commits:** I committed the fixes as 80aca00 and pushed them with this entry.

**Files changed:** solution/lib/engine.py, solution/lib/hooks.py, solution/lib/scan.py, solution/lib/cli.py, solution/skills/never-say-it-twice/SKILL.md, tests/test_plugin.py, README.md, DESIGN.md, this entry.

**Where it stands:** Done and pushed. They still need to record the demo video and submit in the hackathons app before 09:00 CET.
