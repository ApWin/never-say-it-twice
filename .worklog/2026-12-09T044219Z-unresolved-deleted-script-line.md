# A deleted line with no known replacement stays unresolved

**Their words:**
[pasted: their reviewer's report on commit 9e87d7e, about 3 paragraphs. One case still failed: CLAUDE.md said to compile with `npm run build`, package.json only had `compile`. The plugin flagged the line, but when the line was deleted it marked the repair done, because the verifier accepts any deletion when no replacement is known. The reviewer suggested leaving that case unresolved and letting the turn finish, and noted that the existing deletion test only covers a renamed path. The other regressions they replayed passed: the PIN, keeping the person's own files, who said a quote, extending a freeze, folder-specific blocks. So did the main demo with real pytest: the old command was blocked in the next session and the new one allowed, and nothing was learned when zero tests ran.]

**What I did:**
- I reproduced the case as a failing test: a `build` line, only `compile` in package.json, the line deleted. The plugin counted the deletion as a fix.
- I changed the check that decides whether a line was fixed:
  - When nothing known replaces the old command, only a newly written line counts. It must be about the same thing as the old line and name a command or path that exists now.
  - A deletion is left unresolved with a note to check it with the person, and the turn still ends.
  - Adding the missing script also settles it.
- Claude is now told which scripts or Makefile targets do exist, and to ask the person if it can't tell what replaces the line. The session-start note no longer says "Correct or remove it".
- I added five tests (63 now):
  - a deletion is left unresolved;
  - an unrelated new line doesn't count;
  - a correction to another missing script doesn't count;
  - a correction to `npm run compile` counts;
  - adding the `build` script counts.
- All tests pass, both earlier reproduction sets still come out fixed, and `./check` passes. I updated README and DESIGN, committed the fix as 4c76928 and pushed it with this entry.

**Files changed:** solution/lib/hooks.py, solution/lib/scan.py, solution/lib/engine.py, tests/test_plugin.py, README.md, DESIGN.md, this entry.

**Where it stands:** Done and pushed. They still need to record the demo video and submit in the hackathons app before 09:00 CET.
