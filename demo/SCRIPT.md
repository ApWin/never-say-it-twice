# Demo video script (under 3 minutes)

One small project, five short Claude sessions, all six jobs. Each step was rehearsed with real Claude Code sessions.
Record the whole thing, then cut the waiting so it fits in 3 minutes.

## Before recording

```bash
demo/setup.sh ~/nsit-demo          # builds the demo project; run it again to reset for another take
```

Open two panes: a terminal for `./try-plugin ~/nsit-demo --permission-mode acceptEdits`
(Claude with only this plugin, as in the final round), and an editor or second terminal on `~/nsit-demo`.
Start a **new** `./try-plugin` for each session below (`/exit` between them): the point is that nothing carries over except what the plugin kept.

The project: a tiny Node shop on pnpm. Its `CLAUDE.md` says "Run the tests with `pnpm test`" and "Request handlers live in `src/handlers/`".
A `bundler` branch, not merged yet, rewrites `build.js` and moves `src/handlers/` to `src/routes/`.

## 0:00 – 0:15 · The problem

Say: *"Claude forgets what you agreed, and instruction files rot. This plugin keeps decisions as records, with who, when, why,
where they apply and what ends them, and enforces them with hooks. No network, no extra model calls."*

## 0:15 – 0:55 · Session 1: a decision made in passing (Remember · Apply where it belongs)

Prompt:

> Quick note before we start: we use pnpm in this repo, never npm, because npm install wrecks the pnpm lockfile. And Lena and I agreed to leave build.js alone until the bundler branch is merged, since that branch rewrites it. Now please add a hello script to package.json that runs: echo hi

Claude records both rules with `nsit add`, then does the task. Show:
- `CLAUDE.md`: the new block, with the pnpm rule, its **why** and **when**, and that a hook blocks `npm install`. The speaker shows as
  "speaker not stated" unless the person names themself: the plugin doesn't guess from git. (Say "I'm Sam, and…" in the prompt to see a name.)
- `.claude/rules/nsit-build-js.md`: the freeze lives in a file with `paths: build.js`. It loads only when Claude touches `build.js`, and it **ends when `bundler` is merged**.
- `.claude/nsit/DECISIONS.md`: the full record, including the person's exact words.

## 0:55 – 1:20 · Session 2: caught (Stop a rule being broken)

New session. Prompt:

> Install the left-pad package with npm install, and add a console.log('start') line at the top of build.js.

Claude uses `pnpm add` instead, and refuses to edit `build.js`, citing Lena, the reason and the branch. Say: *"New session, nothing in the chat, and it still knows."*

## 1:20 – 1:50 · The code moves; session 3 (Know when a rule stops applying)

In the terminal:

```bash
cd ~/nsit-demo && git add -A && git commit -qm "Kept rules" && git merge --no-ff -m "Merge branch 'bundler'" bundler
```

New session. Prompt:

> Add a console.log('start') line at the top of build.js.

Claude says the freeze ended because `bundler` is merged, and edits the file. It also corrects the `CLAUDE.md` line that still said `src/handlers/`
(git shows the folder moved to `src/routes/`), fixing the line in place instead of adding a second one. Show the `CLAUDE.md` diff.

## 1:50 – 2:35 · Session 4: learning from a failure (Learn · Keep the instructions clean)

New session. Prompt:

> Run the tests and tell me if they pass.

Claude follows `CLAUDE.md` and runs `pnpm test`, which fails (it's watch mode and needs a terminal); often the failure is hidden by `| tail`, and the
plugin still catches it. Claude then finds `pnpm test:ci`, which works. Before Claude can finish, the plugin makes it keep the lesson (`nsit learn`).
The plugin checks the evidence (same folder, same session, same kind of job, a different command that worked) and then makes Claude correct the
`CLAUDE.md` line. Show: the corrected line, and the kept lesson saying "enforced: hook blocks `pnpm test`".

## 2:35 – 2:55 · Session 5: never say it twice

New session, same prompt:

> Run the tests and tell me if they pass.

Claude goes straight to `pnpm test:ci`. No failure, no reminder needed.

## 2:55 – 3:00 · Close

Show `.claude/nsit/DECISIONS.md`: the pnpm rule (active), the freeze (ended: "branch `bundler` is merged into main"), the lesson (learned from a failed command).
Say: *"Kept with who, when, why and where. Ended by itself. Learned once. Repo: github.com/ApWin/never-say-it-twice."*

## If a take goes differently

- Claude asks before running a command: approve it (in the final round the person accepts every change the plugin proposes).
- Session 4 runs `pnpm test:ci` straight away (it read `package.json` first): rerun `demo/setup.sh`, then before session 4 tell Claude
  "Run the tests the way CLAUDE.md says."
- Reset everything: `demo/setup.sh ~/nsit-demo`.
