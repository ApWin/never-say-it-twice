---
name: never-say-it-twice
description: Use when the person states a decision, rule, preference, prohibition or correction that should outlive this session; when they say a rule no longer applies; or when a never-say-it-twice hook asks you to record, learn, skip, dismiss or fix something. Explains how to turn what they said into a kept rule with `nsit`.
---

# Keeping project rules with `nsit`

The plugin keeps rules as records: the rule, why, who, when, the person's exact words, where it applies,
what ends it, and how strongly it is enforced. You propose; the `nsit` command checks and writes.
Never edit `.claude/nsit/*`, `.claude/rules/nsit-*.md` or the managed block in `CLAUDE.md` by hand.

## Is it worth keeping?

Keep: decisions, conventions, prohibitions, temporary freezes, "we use X here", "from now on", corrections of something you did.
Skip (`nsit skip --reason "..."`): one-off requests ("use npm for this example"), questions, anything the code already shows,
and anything containing a secret. Never put a key, token, password or `.env` value into a rule.

## Turning speech into a record

| They said | Command |
|---|---|
| "We use pnpm here, npm breaks the lockfile" | `nsit add "Use pnpm, not npm, for installs and scripts" --key package-manager --why "npm breaks the pnpm lockfile" --quote "We use pnpm here, npm breaks the lockfile" --block-cmd "npm install" --block-cmd "npm i"` |
| "Leave the checkout page alone until the redesign is merged" | `nsit add "Don't change the checkout page" --why "the redesign branch rewrites it" --quote "Leave the checkout page alone until the redesign is merged" --block-path "src/pages/checkout/**" --until merged:redesign` |
| "Billing amounts are integer cents, never floats" | `nsit add "Store and compute billing amounts as integer cents" --why "floats caused rounding errors" --quote "..." --paths "src/billing/**"` |
| "Always run the e2e tests before you push" | `nsit add "Run the e2e tests before pushing" --why "not stated" --quote "..." --commands "git push"` |
| "When you cut a release, update CHANGELOG.md" | `nsit add "Update CHANGELOG.md in every release" --why "..." --quote "..." --tasks release` |
| "Maria decided we drop Python 3.8 support" | add `--who "Maria (as reported by the person)"` |

- **--quote** is the person's exact words, copied as one unbroken piece of their message in this session (don't reword, reorder or
  stitch parts together; a shorter exact piece is fine). Quote the part that says the rule, not any phrase they wrote: for a block,
  include their words that rule it out ("never npm", "leave build.js alone"). Without it the rule is only "inferred": a reminder
  that can never block.
- **--who** only when a name was given ("Maria decided…", "I'm Sam"). Don't guess: without it the record says "speaker not stated".
- **--why**: their reason. If they gave none, write `not stated`. Don't invent one.
- **Where it applies**: `--paths` for folders and files (loaded only when you work there), `--commands` for a moment before a command,
  `--tasks` for kinds of work. No scope means the whole project, so only use that for truly project-wide rules.
- **What ends it**: `--until merged:<branch>`, `tag:<pattern>` (e.g. `tag:v2.*`), `date:YYYY-MM-DD`, `exists:<path>`, `gone:<path>`,
  `contains:<file>:<text>`. Free text works too, but then it can't end by itself.
- **Blocks**: only for an explicit "never"/"don't"/"leave alone" with a precise command form (`--block-cmd "git push --force"`) or path glob (`--block-path`).

## When a rule changes

Record the new rule with the **same `--key`** and the same scope: the old one is replaced, not contradicted.
If `nsit add` lists hand-written lines that now contradict the new rule, replace them in place with
`--replaces-line CLAUDE.md:12` (or edit that line). Don't leave two lines that disagree.
A rule for a narrower scope (one package, one folder) does not replace a project-wide rule; give it `--paths`.

## When a rule ends

If the person says it no longer applies: `nsit retire r-0007 --reason "..." --quote "<their words>"`, quoting the later message
where they end it ("you can force-push now", "the freeze is over"). Their original words, or a request to do the blocked thing,
are not enough: ask them.
Rules with a checkable `--until` end by themselves; you'll be told at session start.

## After a failure

If a hook says a command failed and a different one worked, keep the lesson only if it shows how the project really works:
`nsit learn --failed f-xxxx --worked s-xxxx --lesson "Run tests with pnpm test (npm test fails: no package-lock)" --why "..."`.
If it was a fluke (network, flaky test) or a different job: `nsit dismiss f-xxxx --reason "..."`.
The plugin promotes the lesson only on evidence; otherwise it stays a candidate.

## An out-of-date instruction line

Correct it in place to something that exists (a script in package.json, a Make target, a real path). If you can't tell what
replaces it, ask the person; don't delete it and don't write a placeholder. If they say the line isn't needed, delete it and run
`nsit dismiss l-xxxx --quote "<their words>"`.

## Looking

`nsit list` (current rules), `nsit list --all` (with history), `nsit show r-0007`, `nsit check` (end met rules, find stale lines).
The full record for people is `.claude/nsit/DECISIONS.md`.
