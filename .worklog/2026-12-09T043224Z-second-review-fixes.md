# Second review: fixing what a helper agent found

**Their words:** No new message from them since my last entry. This work continued my reply to their judge's review. A helper agent I had started to probe my fixes had reported back.

**What I did:**
- After the judge's fixes, I had started a helper agent to attack them the way their judge did. It reported 12 more problems. I reproduced each one in a scratch script, and all 12 were real.
- I fixed them myself:
  - **Secrets:** I rewrote the scrubber. It now catches secrets in more forms of `.env` files, in password flags on commands, in URLs, in cookies, and in plain sentences like "the staging password is ...". It catches card, SSN and IBAN numbers. It never rewrites the person's own lines in `CLAUDE.md`.
  - **Quotes:** A quote must now be about the rule it records. A block needs words that forbid something. "thanks" or saying the rule again can't lift a block. Ending a rule needs the person's later words ending it.
  - **Merges:** `merged:<branch>` now requires work from that branch to reach main. An empty branch, a branch reset to main, or a merge of a branch with a similar name doesn't count.
  - **Shell commands:** Commands are now followed through `cd` (absolute paths too), `pushd`/`popd` and subshells. Deleting or moving a folder now counts when a blocked path is inside it.
  - **Smaller fixes:**
    - Hand-written `generated/` and `.env` rules now match.
    - A lesson learned after `cd api` now stays in `api`.
    - Runs with zero tests are now recognised for nine more test tools.
    - A fixed line only counts when it was newly written.
    - Bad Unicode can no longer crash a hook.
- I added 14 tests (58 now). All tests pass, all 12 of the helper's reproductions and all 11 of the judge's now come out fixed, and `./check` passes.
- I ran the five-session demo with real Claude twice. The first run showed one more gap: in session 4, Claude kept the lesson but only offered to fix the outdated `CLAUDE.md` line. I made the end-of-turn check ask once about a line flagged during that same turn. In the rerun, session 4 fixed the line and session 5 went straight to `pnpm test:ci`.
- I updated the README, DESIGN and the skill to match, including the limits: fast-forward and squash merges aren't recognised, and a secret with no telltale shape or word can't be detected.
- I committed the fixes as 0472efc and pushed them to main with this entry.

**Files changed:** solution/lib/scrub.py, solution/lib/engine.py, solution/lib/hooks.py, solution/lib/matching.py, solution/lib/conditions.py, solution/lib/render.py, solution/lib/store.py, solution/skills/never-say-it-twice/SKILL.md, tests/test_plugin.py, README.md, DESIGN.md, this entry.

**Where it stands:** Done. All known problems from both reviews are fixed and pushed. They still need to record the demo video and submit in the hackathons app before 09:00 CET.
