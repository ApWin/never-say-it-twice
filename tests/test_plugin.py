"""Acceptance tests for never-say-it-twice. Run: python3 -m unittest discover -s tests -v

Each test builds a throwaway git repository, drives the plugin through its hooks (the same JSON Claude Code
sends) and its `nsit` command, and checks what was kept and what was decided. No model calls.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(os.path.dirname(HERE), "solution")
LIB = os.path.join(PLUGIN, "lib")
NSIT = os.path.join(PLUGIN, "bin", "nsit")
SESSION = "3f2b9c1e-7a4d-4e8b-9c2a-5d6e7f8a9b0c"  # real sessions have UUIDs


def sh(cwd, *cmd, check=True):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=check)


class Repo:
    def __init__(self, files=None):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="nsit-test-"))
        sh(self.root, "git", "init", "-q", "-b", "main")
        sh(self.root, "git", "config", "user.name", "Test Dev")
        sh(self.root, "git", "config", "user.email", "dev@example.invalid")
        for path, body in (files or {"README.md": "# demo\n"}).items():
            self.write(path, body)
        self.commit("start")
        self.n = 0

    def write(self, path, body):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(body)

    def read(self, path):
        with open(os.path.join(self.root, path)) as fh:
            return fh.read()

    def exists(self, path):
        return os.path.exists(os.path.join(self.root, path))

    def commit(self, msg):
        sh(self.root, "git", "add", "-A")
        sh(self.root, "git", "commit", "-q", "-m", msg)

    def env(self):
        e = dict(os.environ)
        e["CLAUDE_PROJECT_DIR"] = self.root
        return e

    def hook(self, event, payload=None):
        self.n += 1
        data = {"session_id": SESSION, "cwd": self.root, "hook_event_name": event}
        data.update(payload or {})
        out = subprocess.run([sys.executable, "-B", os.path.join(LIB, "hooks.py"), event], input=json.dumps(data),
                             capture_output=True, text=True, cwd=self.root, env=self.env())
        log = os.path.join(self.root, ".claude", "nsit", "runtime", "errors.log")
        if os.path.exists(log):
            raise AssertionError("hook error:\n" + open(log).read())
        return json.loads(out.stdout) if out.stdout.strip() else {}

    def prompt(self, text, pid=None):
        self.n += 1
        return self.hook("prompt", {"prompt": text, "prompt_id": pid or "prompt-0a1b2c3d-%04d-4e5f-8a9b-0c1d2e3f4a5b" % self.n})

    def bash(self, command, tool_id=None, cwd=None, session=None):
        """PreToolUse for a Bash call. Returns (denied, reason_or_context)."""
        self.n += 1
        payload = {"tool_name": "Bash", "tool_input": {"command": command},
                   "tool_use_id": tool_id or "toolu_01Puj9EhGemQQ9WwKUNbp%04dZZ" % self.n}
        if cwd:
            payload["cwd"] = os.path.join(self.root, cwd)
        if session:
            payload["session_id"] = session
        out = self.hook("pre-tool", payload)
        hso = out.get("hookSpecificOutput") or {}
        return hso.get("permissionDecision") == "deny", hso.get("permissionDecisionReason") or hso.get("additionalContext") or ""

    def edit(self, path, tool_id=None):
        self.n += 1
        out = self.hook("pre-tool", {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.root, path)},
                                     "tool_use_id": tool_id or "t%d" % self.n})
        hso = out.get("hookSpecificOutput") or {}
        return hso.get("permissionDecision") == "deny", hso.get("permissionDecisionReason") or ""

    def ran(self, command, ok=True, error="", tool_id=None, cwd=None):
        self.n += 1
        tid = tool_id or "t%d" % self.n
        extra = {"cwd": os.path.join(self.root, cwd)} if cwd else {}
        if ok:
            return self.hook("post-tool", dict(extra, tool_name="Bash", tool_input={"command": command},
                                               tool_use_id=tid, tool_response={"stdout": error, "stderr": ""}))
        return self.hook("post-failure", dict(extra, tool_name="Bash", tool_input={"command": command},
                                              tool_use_id=tid, error=error))

    def plugin_files_text(self):
        """Everything the plugin may have written: all files except the project's own .env and .git."""
        blob = ""
        for dirpath, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d != ".git"]
            for f in files:
                if f == ".env" or f.startswith(".env"):
                    continue
                with open(os.path.join(dirpath, f), errors="ignore") as fh:
                    blob += "\n" + fh.read()
        return blob

    def nsit(self, *args, check=True):
        out = subprocess.run([NSIT, *args], capture_output=True, text=True, cwd=self.root, env=self.env())
        if check and out.returncode != 0:
            raise AssertionError("nsit %s failed: %s %s" % (args, out.stdout, out.stderr))
        return out.stdout + out.stderr

    def ledger(self):
        with open(os.path.join(self.root, ".claude", "nsit", "ledger.json")) as fh:
            return json.load(fh)

    def runtime(self):
        with open(os.path.join(self.root, ".claude", "nsit", "runtime", "state.json")) as fh:
            return json.load(fh)

    def rule(self, rid):
        return next(r for r in self.ledger()["rules"] if r["id"] == rid)

    def stop(self, active=False):
        return self.hook("stop", {"stop_hook_active": active})

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


class Base(unittest.TestCase):
    files = None

    def setUp(self):
        self.r = Repo(self.files)
        self.r.hook("session-start", {"source": "startup"})

    def tearDown(self):
        self.r.cleanup()


# ---------- 1. Remember what was agreed, and why ----------

class RememberTest(Base):
    def test_decision_in_passing_keeps_who_when_why_and_quote(self):
        out = self.r.prompt("btw we agreed with Anna to keep money as integer cents in billing, floats bit us last year")
        self.assertIn("lasting decision", json.dumps(out))
        msg = self.r.nsit("add", "Keep money as integer cents", "--why", "floats caused rounding bugs last year",
                          "--quote", "keep money as integer cents in billing", "--who", "Anna (as reported by Test Dev)",
                          "--paths", "src/billing/**")
        self.assertIn("r-0001", msg)
        rule = self.r.rule("r-0001")
        self.assertEqual(rule["evidence"], "explicit")
        self.assertTrue(rule["when"])
        self.assertIn("Anna", rule["who"])
        rules_file = self.r.read(".claude/rules/nsit-src-billing.md")
        self.assertIn('paths:\n  - "src/billing/**"', rules_file)
        self.assertIn("Why: floats caused rounding bugs last year", rules_file)
        decisions = self.r.read(".claude/nsit/DECISIONS.md")
        self.assertIn('"keep money as integer cents in billing"', decisions)

    def test_a_reworded_quote_is_not_the_persons_words(self):
        self.r.prompt("keep money as integer cents in billing, never dollars")
        out = self.r.nsit("add", "Keep money as integer dollars", "--quote",
                          "keep money as integer dollars in billing, never cents")
        self.assertIn("inferred", out)
        self.assertEqual(self.r.rule("r-0001")["evidence"], "inferred")
        self.r.nsit("add", "Keep money as integer cents", "--quote", "Keep money as integer cents in billing")
        self.assertEqual(self.r.rule("r-0002")["evidence"], "explicit")

    def test_quote_ending_where_the_sentence_ends(self):
        self.r.prompt("Quick note: we use pnpm in this repo, never npm, because npm install wrecks the pnpm lockfile. "
                      "And leave build.js alone until the bundler branch is merged, since that branch rewrites it. Thanks!")
        self.r.nsit("add", "Use pnpm, never npm", "--quote",
                    "we use pnpm in this repo, never npm, because npm install wrecks the pnpm lockfile",
                    "--block-cmd", "npm install")
        self.r.nsit("add", "Leave build.js alone", "--quote",
                    "leave build.js alone until the bundler branch is merged, since that branch rewrites it",
                    "--block-path", "build.js")
        self.assertEqual([r["evidence"] for r in self.r.ledger()["rules"]], ["explicit", "explicit"])

    def test_speaker_is_not_guessed_from_git(self):
        self.r.prompt("we use pnpm here")
        self.r.nsit("add", "Use pnpm", "--quote", "we use pnpm here")
        self.assertEqual(self.r.rule("r-0001")["who"], "speaker not stated")
        self.assertNotIn("Test Dev", self.r.read("CLAUDE.md"))
        self.assertIn("speaker not stated", self.r.read("CLAUDE.md"))

    def test_unrecorded_decision_blocks_stop_once(self):
        self.r.prompt("from now on never commit directly to main")
        first = self.r.stop()
        self.assertEqual(first.get("decision"), "block")
        second = self.r.stop(active=True)
        self.assertNotEqual(second.get("decision"), "block")
        self.assertIn("unresolved", second.get("systemMessage", ""))
        self.assertEqual(self.r.stop(), {})  # never asked twice

    def test_generated_text_is_not_evidence(self):
        self.r.prompt("we use pnpm here")
        self.r.nsit("add", "Use pnpm", "--quote", "we use pnpm here", "--key", "pm")
        claude_md = self.r.read("CLAUDE.md")
        self.r.prompt("ok thanks")
        out = self.r.nsit("add", "Use pnpm and never yarn", "--quote", claude_md.splitlines()[-2][:60], "--key", "pm2")
        self.assertIn("inferred", out)
        self.assertEqual(self.r.rule("r-0002")["evidence"], "inferred")


# ---------- 2. Know when a rule stops applying ----------

class ExpiryTest(Base):
    files = {"README.md": "# demo\n", "app/checkout/page.tsx": "export default 1\n"}

    def test_freeze_ends_when_branch_is_merged(self):
        sh(self.r.root, "git", "checkout", "-q", "-b", "redesign")
        sh(self.r.root, "git", "checkout", "-q", "main")
        self.r.prompt("leave the checkout page alone until the redesign is merged")
        self.r.nsit("add", "Don't change the checkout page", "--why", "the redesign rewrites it",
                    "--quote", "leave the checkout page alone until the redesign is merged",
                    "--block-path", "app/checkout/**", "--until", "merged:redesign")
        denied, reason = self.r.edit("app/checkout/page.tsx")
        self.assertTrue(denied, "branch with no new commits must not count as merged")
        self.assertIn("redesign", reason)
        self.assertFalse(self.r.edit("README.md")[0], "the freeze applies only to its folder")
        sh(self.r.root, "git", "checkout", "-q", "redesign")
        self.r.write("app/checkout/page.tsx", "export default 2\n")
        self.r.commit("redesign")
        sh(self.r.root, "git", "checkout", "-q", "main")
        sh(self.r.root, "git", "merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
        ctx = self.r.hook("session-start", {"source": "startup"})
        self.assertIn("Ended r-0001", json.dumps(ctx))
        self.assertFalse(self.r.edit("app/checkout/page.tsx")[0])
        self.assertEqual(self.r.rule("r-0001")["status"], "expired")
        self.assertFalse(self.r.exists(".claude/rules/nsit-app-checkout.md"))

    def test_uncheckable_end_keeps_explicit_restriction(self):
        self.r.prompt("don't touch the checkout page until the billing release ships")
        self.r.nsit("add", "Don't touch the checkout page", "--quote",
                    "don't touch the checkout page until the billing release ships",
                    "--block-path", "app/checkout/**", "--until", "merged:no-such-branch")
        self.r.hook("session-start", {"source": "startup"})
        self.assertEqual(self.r.rule("r-0001")["status"], "unresolved")
        self.assertTrue(self.r.edit("app/checkout/page.tsx")[0], "uncertain must not mean gone")

    def test_extending_a_freeze_replaces_its_end(self):
        self.r.prompt("freeze the billing folder until we tag v2")
        self.r.nsit("add", "Freeze billing", "--quote", "freeze the billing folder until we tag v2",
                    "--until", "tag:v2", "--block-path", "app/billing/**")
        self.r.prompt("extend the billing freeze until v3")
        out = self.r.nsit("add", "Freeze billing", "--quote", "extend the billing freeze until v3",
                          "--until", "tag:v3", "--block-path", "app/billing/**")
        self.assertIn("Replaced r-0001", out)
        sh(self.r.root, "git", "tag", "v2")
        self.r.hook("session-start", {"source": "startup"})
        self.assertTrue(self.r.edit("app/billing/x.ts")[0], "tagging v2 must not lift a freeze that now runs to v3")
        sh(self.r.root, "git", "tag", "v3")
        self.r.hook("session-start", {"source": "startup"})
        self.assertFalse(self.r.edit("app/billing/x.ts")[0])

    def test_tag_condition(self):
        self.r.prompt("keep the v1 API until we tag v2")
        self.r.nsit("add", "Keep the v1 API endpoints", "--quote", "keep the v1 API until we tag v2", "--until", "tag:v2*")
        sh(self.r.root, "git", "tag", "v2.0.0")
        self.r.hook("session-start", {"source": "startup"})
        self.assertEqual(self.r.rule("r-0001")["status"], "expired")
        self.assertNotIn("v1 API", self.r.read("CLAUDE.md") if self.r.exists("CLAUDE.md") else "")


class StaleTest(Base):
    files = {"README.md": "# demo\n", "services/api/tests/test_a.py": "def test_a():\n    assert True\n",
             "CLAUDE.md": "# Project\n\n- Run the API tests with `pytest services/api/tests`.\n- Build with `npm run build`.\n",
             "package.json": '{"scripts": {"compile": "tsc"}}\n'}

    def test_moved_path_and_missing_script_are_flagged_and_repair_is_forced_once(self):
        sh(self.r.root, "git", "mv", "services/api/tests", "services/api/test")
        self.r.commit("move tests")
        ctx = json.dumps(self.r.hook("session-start", {"source": "startup"}))
        self.assertIn("moved to `services/api/test`", ctx)
        self.assertIn("no `build` script", ctx)
        block = self.r.stop()
        self.assertEqual(block.get("decision"), "block")
        # Claude fixes one line and not the other
        self.r.write("CLAUDE.md", self.r.read("CLAUDE.md").replace("services/api/tests", "services/api/test"))
        after = self.r.stop(active=True)
        self.assertNotEqual(after.get("decision"), "block")
        self.assertIn("npm run build", after.get("systemMessage", ""))
        self.assertNotIn("services/api/tests", after.get("systemMessage", ""))


# ---------- 3. Apply a rule only where it belongs ----------

class ScopeTest(Base):
    def test_path_rule_stays_out_of_claude_md(self):
        self.r.prompt("in the mobile app we always use expo router")
        self.r.nsit("add", "Use expo-router for navigation", "--quote", "in the mobile app we always use expo router",
                    "--paths", "apps/mobile/**")
        self.assertFalse(self.r.exists("CLAUDE.md"))
        self.assertTrue(self.r.exists(".claude/rules/nsit-apps-mobile.md"))

    def test_other_package_rule_coexists(self):
        self.r.prompt("we use pnpm throughout this repository")
        self.r.nsit("add", "Use pnpm", "--key", "package-manager", "--quote", "we use pnpm throughout this repository")
        self.r.prompt("the examples folder uses npm though")
        out = self.r.nsit("add", "Use npm in examples", "--key", "package-manager",
                          "--quote", "the examples folder uses npm though", "--paths", "examples/**")
        self.assertIn("alongside r-0001", out)
        self.assertEqual(self.r.rule("r-0001")["status"], "active")
        self.assertIn("Use pnpm", self.r.read("CLAUDE.md"))

    def test_written_rule_in_a_folder_applies_only_there(self):
        self.r.write("mobile/CLAUDE.md", "# Mobile\n\n- Never run `npm install` here; use `yarn`.\n")
        self.r.write("api/x.txt", "x\n")
        self.r.commit("folders")
        self.r.hook("session-start", {"source": "startup"})
        for cmd, cwd in (("cd api && npm install", None), ("npm install", "api"), ("npm install", None)):
            denied, ctx = self.r.bash(cmd, cwd=cwd)
            self.assertFalse(denied, cmd)
            self.assertNotIn("written rule", ctx, "%s in %s got the mobile rule" % (cmd, cwd or "the root"))
        denied, ctx = self.r.bash("cd mobile && npm install")
        self.assertIn("violation 1", ctx)
        self.assertTrue(self.r.bash("npm install", cwd="mobile")[0], "second time in mobile/: blocked")
        self.assertFalse(self.r.bash("npm install", cwd="api")[0], "still free in api/")

    def test_explicit_block_for_a_folder_stays_in_it(self):
        self.r.prompt("in examples we never use pnpm")
        self.r.nsit("add", "Use npm in examples", "--quote", "in examples we never use pnpm",
                    "--paths", "examples/**", "--block-cmd", "pnpm install")
        self.assertTrue(self.r.bash("cd examples && pnpm install")[0])
        self.assertFalse(self.r.bash("pnpm install")[0])

    def test_moment_rule_pauses_once_before_its_command(self):
        self.r.prompt("always run the e2e suite before you push")
        self.r.nsit("add", "Run the e2e suite before pushing", "--quote", "always run the e2e suite before you push",
                    "--commands", "git push")
        self.assertFalse(self.r.bash("git status")[0])
        denied, reason = self.r.bash("git push origin main")
        self.assertTrue(denied)
        self.assertIn("e2e", reason)
        self.assertFalse(self.r.bash("git push origin main")[0], "paused once, not every time")

    def test_task_rule_arrives_with_matching_prompt_only(self):
        self.r.prompt("when we cut a release, bump CHANGELOG.md")
        self.r.nsit("add", "Update CHANGELOG.md in every release", "--quote", "when we cut a release, bump CHANGELOG.md",
                    "--tasks", "release")
        self.assertIn("CHANGELOG", json.dumps(self.r.prompt("please prepare the release")))
        self.assertNotIn("CHANGELOG", json.dumps(self.r.prompt("fix the login bug")))


# ---------- 4. Learn from what went wrong ----------

class LearnTest(Base):
    files = {"README.md": "# demo\n", "CLAUDE.md": "# Project\n\n- Run tests with `npm test`.\n"}

    def _pair(self, fail_err, worked="pnpm test"):
        self.r.ran("npm test", ok=False, error=fail_err)
        self.r.ran(worked, ok=True)
        rt = self.r.runtime()
        return rt["failures"][-1]["id"], rt["successes"][-1]["id"]

    def test_wrong_command_becomes_a_block_with_the_alternative(self):
        f, s = self._pair("Exit code 1\nnpm error This project is configured to use pnpm")
        stop = self.r.stop()
        self.assertIn("nsit learn --failed %s" % f, stop.get("reason", ""))
        out = self.r.nsit("learn", "--failed", f, "--worked", s, "--lesson", "Run tests with pnpm test",
                          "--why", "the project is configured for pnpm")
        self.assertIn("Kept lesson", out)
        self.assertIn("CLAUDE.md:3", out, "the stale instruction must be pointed out")
        denied, reason = self.r.bash("npm test")
        self.assertTrue(denied)
        self.assertIn("pnpm test", reason)

    def test_unrelated_success_is_not_a_lesson(self):
        f, s = self._pair("Exit code 127\nnpm: command not found", worked="git status")
        out = self.r.nsit("learn", "--failed", f, "--worked", s, "--lesson", "Use git status")
        self.assertIn("candidate", out)
        self.assertFalse(self.r.bash("npm test")[0])

    def test_failing_tests_are_not_a_wrong_command(self):
        f, s = self._pair("Exit code 1\nFAIL src/a.test.js\n  1 failed, 3 passed", worked="pnpm test")
        out = self.r.nsit("learn", "--failed", f, "--worked", s, "--lesson", "Use pnpm test")
        self.assertIn("candidate", out)

    def test_transient_failure_is_ignored(self):
        self.r.ran("npm install", ok=False, error="Exit code 1\nnpm error network ETIMEDOUT")
        self.r.ran("pnpm install", ok=True)
        self.assertEqual(self.r.stop(), {})

    def test_failure_hidden_by_a_pipe_is_still_a_failure(self):
        out = self.r.ran("pnpm test 2>&1 | tail -40", ok=True,
                         error="pnpm test starts watch mode, which needs an interactive terminal.\n ELIFECYCLE  Test failed.")
        self.assertIn("pipe only hid", json.dumps(out))
        self.r.ran("pnpm test:ci", ok=True)
        rt = self.r.runtime()
        f, s = rt["failures"][-1], rt["successes"][-1]
        self.assertEqual(f["cmd"], "pnpm test")
        self.r.write("CLAUDE.md", "# Project\n\n- Run tests with `pnpm test`.\n")
        out = self.r.nsit("learn", "--failed", f["id"], "--worked", s["id"], "--lesson", "Run tests once with pnpm test:ci",
                          "--why", "pnpm test is watch mode and needs a terminal")
        self.assertIn("Kept lesson", out)
        denied, reason = self.r.bash("pnpm test 2>&1 | tail -40")
        self.assertTrue(denied)
        self.assertIn("pnpm test:ci", reason)
        self.assertFalse(self.r.bash("pnpm test:ci")[0])
        self.assertEqual(self.r.stop().get("decision"), "block")  # the CLAUDE.md line must be corrected
        self.r.write("CLAUDE.md", "# Project\n\n- Run tests with `pnpm test:ci`.\n")
        self.assertNotIn("still says", self.r.stop(active=True).get("systemMessage", ""))

    def test_zero_tests_is_not_a_pass(self):
        out = self.r.ran("pytest services/api/tests", ok=True, error="collected 0 items\n\nno tests ran in 0.01s")
        self.assertIn("zero tests", json.dumps(out))
        rt = self.r.runtime()
        self.assertEqual(rt["successes"], [], "a run with no tests is not a success")
        self.assertEqual(rt["failures"][-1]["kind"], "no-tests")

    def test_no_tests_found_cannot_be_the_fix(self):
        self.r.ran("npm test", ok=False, error="Exit code 1\nnpm error Missing script: test")
        self.r.ran("pnpm test", ok=True, error="No tests found, exiting with code 0")
        rt = self.r.runtime()
        self.assertEqual(rt["successes"], [])
        self.assertNotIn("nsit learn", json.dumps(self.r.stop()))
        self.assertFalse(any(x["enforcement"] == "block" for x in self.r.ledger().get("rules", [])) if
                         self.r.exists(".claude/nsit/ledger.json") else False)

    def test_ten_passing_is_not_zero(self):
        self.assertNotIn("zero tests", json.dumps(self.r.ran("npx mocha", ok=True, error="  10 passing (20ms)")))
        self.assertEqual(len(self.r.runtime()["successes"]), 1)

    def test_unclear_failure_teaches_a_reminder_not_a_block(self):
        self.r.ran("npm test", ok=False, error="Exit code 1")
        self.r.ran("pnpm test", ok=True, error="5 passed")
        rt = self.r.runtime()
        self.r.nsit("learn", "--failed", rt["failures"][-1]["id"], "--worked", rt["successes"][-1]["id"],
                    "--lesson", "Use pnpm test")
        self.assertFalse(self.r.bash("npm test")[0])

    def test_lesson_learned_in_a_folder_applies_there(self):
        self.r.write("web/package.json", "{}\n")
        self.r.ran("npm test", ok=False, error="Exit code 1\nThis project is configured to use yarn", cwd="web")
        self.r.ran("yarn test", ok=True, error="Tests: 4 passed, 4 total", cwd="web")
        rt = self.r.runtime()
        out = self.r.nsit("learn", "--failed", rt["failures"][-1]["id"], "--worked", rt["successes"][-1]["id"],
                          "--lesson", "Run the web tests with yarn test")
        self.assertIn("in `web/`", out)
        self.assertTrue(self.r.bash("cd web && npm test")[0])
        self.assertTrue(self.r.bash("npm test", cwd="web")[0])
        self.assertFalse(self.r.bash("npm test")[0], "the root is not web/")


# ---------- 5. Keep the instructions clean ----------

class CleanTest(Base):
    files = {"README.md": "# demo\n", "CLAUDE.md": "# Project\n\n- Format code with `prettier`.\n- Keep PRs small.\n"}

    def test_changed_convention_replaces_instead_of_appending(self):
        self.r.prompt("we use pnpm")
        self.r.nsit("add", "Use pnpm for scripts", "--key", "package-manager", "--quote", "we use pnpm")
        self.r.prompt("we moved to bun last week, pnpm is gone")
        out = self.r.nsit("add", "Use bun for scripts", "--key", "package-manager",
                          "--quote", "we moved to bun last week, pnpm is gone")
        self.assertIn("Replaced r-0001", out)
        md = self.r.read("CLAUDE.md")
        self.assertIn("Use bun", md)
        self.assertNotIn("Use pnpm", md)
        self.assertEqual(md.count("[nsit:"), 1)

    def test_restating_is_a_no_op(self):
        self.r.prompt("use pnpm")
        self.r.nsit("add", "Use pnpm for scripts", "--key", "pm", "--quote", "use pnpm")
        out = self.r.nsit("add", "Use pnpm for scripts", "--key", "pm", "--quote", "use pnpm")
        self.assertIn("Already recorded", out)
        self.assertEqual(len(self.r.ledger()["rules"]), 1)

    def test_hand_written_line_replaced_in_place(self):
        self.r.prompt("we format with biome now, not prettier")
        out = self.r.nsit("add", "Format code with `biome format`", "--key", "formatter",
                          "--quote", "we format with biome now, not prettier", "--replaces-line", "CLAUDE.md:3")
        self.assertIn("in place", out)
        lines = self.r.read("CLAUDE.md").splitlines()
        self.assertIn("biome format", lines[2])
        self.assertNotIn("prettier`", self.r.read("CLAUDE.md"))
        self.assertIn("Keep PRs small", lines[3])

    def _missing_script(self):
        self.r.write("package.json", json.dumps({"name": "x", "scripts": {"compile": "tsc", "test": "node --test"}}))
        self.r.write("CLAUDE.md", "# Project\n\n- Compile with `npm run build`.\n- Keep PRs small.\n")
        self.r.commit("scripts")
        ctx = json.dumps(self.r.hook("session-start", {"source": "startup"}))
        self.assertIn("no `build` script", ctx)
        self.assertIn("compile", ctx, "the scripts that do exist are named, so Claude can correct the line")
        stop = self.r.stop()
        self.assertEqual(stop.get("decision"), "block")
        self.assertIn("ask the person", stop.get("reason", ""))

    def test_deleting_a_line_with_no_known_replacement_is_left_unresolved(self):
        self._missing_script()
        self.r.write("CLAUDE.md", "# Project\n\n- Keep PRs small.\n")  # deleted, not corrected
        last = self.r.stop(active=True)
        self.assertNotEqual(last.get("decision"), "block", "the turn may finish")
        self.assertIn("left unresolved: CLAUDE.md:3 was removed", last.get("systemMessage", ""))
        self.assertTrue(all(not i.get("done") for i in self.r.runtime()["stale"]))

    def test_unrelated_new_line_is_not_a_correction(self):
        self._missing_script()
        self.r.write("CLAUDE.md", "# Project\n\n- Keep PRs small.\n- Run `npm test` before pushing.\n")
        self.assertIn("left unresolved", json.dumps(self.r.stop(active=True)))

    def test_line_corrected_to_a_script_that_exists(self):
        self._missing_script()
        self.r.write("CLAUDE.md", "# Project\n\n- Compile with `npm run compile`.\n- Keep PRs small.\n")
        self.assertNotIn("left unresolved", json.dumps(self.r.stop(active=True)))

    def test_line_corrected_to_another_missing_script(self):
        self._missing_script()
        self.r.write("CLAUDE.md", "# Project\n\n- Compile with `npm run bild`.\n- Keep PRs small.\n")
        self.assertIn("left unresolved", json.dumps(self.r.stop(active=True)))

    def test_line_made_right_by_adding_the_script(self):
        self._missing_script()
        self.r.write("package.json", json.dumps({"name": "x", "scripts": {"build": "tsc", "compile": "tsc"}}))
        self.assertNotIn("left unresolved", json.dumps(self.r.stop(active=True)))

    def test_a_placeholder_is_not_a_correction(self):
        for placeholder in ("- Compile with `TODO`.", "- Compile with `<command>`.", "- Compile with `FIXME`."):
            self.tearDown()
            self.setUp()  # a fresh project for each placeholder
            self._missing_script()
            self.r.write("CLAUDE.md", "# Project\n\n%s\n- Keep PRs small.\n" % placeholder)
            self.assertIn("left unresolved", json.dumps(self.r.stop(active=True)), placeholder)

    def test_a_make_target_that_exists_is_a_correction(self):
        self._missing_script()
        self.r.write("Makefile", "compile:\n\ttsc\n")
        self.r.write("CLAUDE.md", "# Project\n\n- Compile with `make compile`.\n- Keep PRs small.\n")
        self.assertNotIn("left unresolved", json.dumps(self.r.stop(active=True)))

    def _deleted_and_reopened(self):
        self._missing_script()
        self.r.write("CLAUDE.md", "# Project\n\n- Keep PRs small.\n")
        self.assertIn("left unresolved", json.dumps(self.r.stop(active=True)))
        self.r.hook("session-end", {"reason": "exit"})
        return json.dumps(self.r.hook("session-start", {"source": "startup"}))

    def test_an_open_line_fix_carries_into_the_next_session(self):
        ctx = self._deleted_and_reopened()
        self.assertIn("Still open from an earlier session", ctx)
        self.assertIn("npm run build", ctx)
        item = next(i for i in self.r.runtime()["stale"] if not i.get("done"))
        self.assertIn("nsit dismiss %s" % item["id"], ctx)
        again = json.dumps(self.r.hook("session-start", {"source": "startup"}))
        self.assertIn("Still open from an earlier session", again, "still there until fixed or dismissed")
        self.assertNotEqual(self.r.stop().get("decision"), "block", "asked once already; the note doesn't nag")

    def test_an_open_line_fix_is_settled_by_a_later_correction(self):
        self._deleted_and_reopened()
        self.r.write("CLAUDE.md", "# Project\n\n- Compile with `npm run compile`.\n- Keep PRs small.\n")
        ctx = json.dumps(self.r.hook("session-start", {"source": "startup"}))
        self.assertNotIn("Still open", ctx)

    def test_only_the_person_can_dismiss_an_open_line_fix(self):
        self._deleted_and_reopened()
        lid = next(i for i in self.r.runtime()["stale"] if not i.get("done"))["id"]
        self.assertIn("Refused", self.r.nsit("dismiss", lid, "--reason", "cleanup", check=False))
        self.r.prompt("ok thanks")
        self.assertIn("Refused", self.r.nsit("dismiss", lid, "--quote", "ok thanks", check=False))
        self.r.prompt("we don't need the compile line anymore, the build runs in CI")
        out = self.r.nsit("dismiss", lid, "--quote", "we don't need the compile line anymore")
        self.assertIn("Dismissed", out)
        self.assertNotIn("Still open", json.dumps(self.r.hook("session-start", {"source": "startup"})))

    def test_lower_authority_does_not_override_the_person(self):
        self.r.prompt("we use pnpm")
        self.r.nsit("add", "Use pnpm", "--key", "pm", "--quote", "we use pnpm")
        out = self.r.nsit("add", "Use npm", "--key", "pm", "--inferred")
        self.assertIn("unresolved", out)
        self.assertEqual(self.r.rule("r-0001")["status"], "active")
        md = self.r.read("CLAUDE.md")
        self.assertIn("Use pnpm", md)
        self.assertNotIn("Use npm", md, "a conflicting rule waits for the person; it is not an instruction")
        self.assertIn("Use npm", self.r.read(".claude/nsit/DECISIONS.md"))

    def test_deleting_a_stale_line_is_not_a_repair(self):
        self.r.write("tests/legacy/test_a.py", "def test_a():\n    pass\n")
        self.r.write("CLAUDE.md", "# Project\n\n- Run `pytest tests/legacy`.\n- Keep PRs small.\n")
        self.r.commit("tests")
        sh(self.r.root, "git", "mv", "tests/legacy", "tests/current")
        self.r.commit("move")
        self.r.hook("session-start", {"source": "startup"})
        self.assertEqual(self.r.stop().get("decision"), "block")
        self.r.write("CLAUDE.md", "# Project\n\n- Keep PRs small.\n")  # deleted, not corrected
        msg = self.r.stop(active=True).get("systemMessage", "")
        self.assertIn("no corrected line says `tests/current`", msg)


# ---------- 6. Stop a rule being broken again ----------

class BlockTest(Base):
    files = {"README.md": "# demo\n", "CLAUDE.md": "# Project\n\n- Never run `npm install`; use `pnpm install`.\n"}

    def test_written_rule_escalates_to_a_block(self):
        denied, ctx = self.r.bash("npm install lodash")
        self.assertFalse(denied)
        self.assertIn("violation 1", ctx)
        denied, reason = self.r.bash("cd web && npm install")
        self.assertTrue(denied)
        self.assertIn("broken 2 times", reason)
        self.assertFalse(self.r.bash("pnpm install")[0])
        self.assertFalse(self.r.bash("echo 'npm install'")[0])

    def test_same_event_twice_counts_once(self):
        self.r.bash("npm install", tool_id="same")
        self.r.bash("npm install", tool_id="same")
        doc = [r for r in self.r.ledger()["rules"] if r["evidence"] == "doc"][0]
        self.assertEqual(doc["counts"]["violations"], 1)

    def test_explicit_prohibition_blocks_at_once(self):
        self.r.prompt("never force-push, ever")
        self.r.nsit("add", "Never force-push", "--quote", "never force-push, ever", "--block-cmd", "git push --force",
                    "--block-cmd", "git push -f")
        self.assertTrue(self.r.bash("git push --force origin main")[0])
        self.assertTrue(self.r.bash("git push origin main -f")[0])
        self.assertFalse(self.r.bash("git push origin main")[0])

    def test_hand_written_nsit_named_file_is_the_persons(self):
        self.r.write(".claude/rules/nsit-team.md", "# Team rules\n\n- Review every PR.\n")
        self.r.commit("team rules")
        self.r.hook("session-start", {"source": "startup"})
        self.r.prompt("in web we use pnpm")
        self.r.nsit("add", "Use pnpm in web", "--quote", "in web we use pnpm", "--paths", "web/**")
        self.r.hook("session-start", {"source": "startup"})
        self.assertEqual(self.r.read(".claude/rules/nsit-team.md"), "# Team rules\n\n- Review every PR.\n")
        self.assertFalse(self.r.edit(".claude/rules/nsit-team.md")[0], "the person's file stays editable")
        self.assertTrue(self.r.edit(".claude/rules/nsit-web.md")[0], "the generated one is protected")

    def test_claude_cannot_lift_a_block_itself(self):
        self.r.prompt("never force-push")
        self.r.nsit("add", "Never force-push", "--quote", "never force-push", "--block-cmd", "git push --force")
        out = self.r.nsit("retire", "r-0002", "--reason", "need it", check=False)
        self.assertIn("Refused", out)
        self.assertTrue(self.r.edit(".claude/nsit/ledger.json")[0])


class ReleaseScenarioTest(Base):
    """The promise at the centre of the plugin, end to end: an instruction goes stale, the wrong command fails,
    the right one runs real tests, the lesson is kept narrowly, the line is corrected in place, and the next
    session gets it right. Then the same story where the "fix" ran zero tests: nothing may be learned from it."""
    files = {"README.md": "# demo\n", "tests/legacy/test_a.py": "def test_a():\n    pass\n",
             "CLAUDE.md": "# Project\n\n- Run the tests with `pytest tests/legacy`.\n- Keep PRs small.\n"}

    def setUp(self):
        super().setUp()
        sh(self.r.root, "git", "mv", "tests/legacy", "tests/current")
        self.r.commit("move the tests")
        self.ctx = json.dumps(self.r.hook("session-start", {"source": "startup"}))

    def test_old_path_fails_new_path_runs_three_tests(self):
        self.assertIn("moved to `tests/current`", self.ctx)
        self.r.ran("pytest tests/legacy", ok=False, error="Exit code 4\nERROR: file or directory not found: tests/legacy")
        self.r.ran("pytest tests/current", ok=True, error="3 passed in 0.02s")
        stop = self.r.stop()
        self.assertEqual(stop.get("decision"), "block")
        rt = self.r.runtime()
        out = self.r.nsit("learn", "--failed", rt["failures"][-1]["id"], "--worked", rt["successes"][-1]["id"],
                          "--lesson", "Run the tests with pytest tests/current", "--why", "the tests moved")
        self.assertIn("`pytest tests/legacy` is now blocked", out)
        self.assertIn("file, folder, module or tool is missing", self.r.rule("r-0001")["source"]["ref"])
        self.assertFalse(self.r.bash("pytest tests/current")[0], "the block must never stop the fix")
        self.assertFalse(self.r.bash("pytest -q tests/current")[0])
        # corrected in place, not appended and not deleted
        self.r.write("CLAUDE.md", "# Project\n\n- Run the tests with `pytest tests/current`.\n- Keep PRs small.\n")
        self.assertNotIn("left unresolved", json.dumps(self.r.stop(active=True)))
        mine = self.r.read("CLAUDE.md").split("<!-- never-say-it-twice:begin")[0]
        self.assertEqual(mine.count("pytest tests/current"), 1, "one corrected line, no second one added")
        self.assertNotIn("tests/legacy", mine)
        # a fresh session
        fresh = "9a8b7c6d-1e2f-4a3b-8c4d-5e6f7a8b9c0d"
        self.r.hook("session-start", {"source": "startup", "session_id": fresh})
        self.assertFalse(self.r.bash("pytest tests/current", session=fresh)[0])
        denied, reason = self.r.bash("pytest tests/legacy", session=fresh)
        self.assertTrue(denied)
        self.assertIn("pytest tests/current", reason)

    def test_a_line_flagged_by_the_lesson_is_asked_for_in_the_same_turn(self):
        self.r.ran("pytest tests/legacy", ok=False, error="Exit code 4\nERROR: file or directory not found: tests/legacy")
        self.r.ran("pytest tests/current", ok=True, error="3 passed in 0.02s")
        self.r.stop()
        rt = self.r.runtime()
        self.r.nsit("learn", "--failed", rt["failures"][-1]["id"], "--worked", rt["successes"][-1]["id"],
                    "--lesson", "Run the tests with pytest tests/current", "--why", "the tests moved")
        again = self.r.stop(active=True)  # Claude kept the lesson but left the line as it was
        self.assertEqual(again.get("decision"), "block")
        self.assertIn("CLAUDE.md:3 is out of date", again.get("reason", ""))
        last = self.r.stop(active=True)  # asked once only: no loop
        self.assertNotEqual(last.get("decision"), "block")
        self.assertIn("left unresolved", json.dumps(last))

    def test_new_path_collecting_zero_tests_teaches_nothing(self):
        self.r.ran("pytest tests/legacy", ok=False, error="Exit code 4\nERROR: file or directory not found: tests/legacy")
        self.r.ran("pytest tests/current", ok=False, error="Exit code 5\ncollected 0 items\n\nno tests ran in 0.01s")
        self.r.ran("pytest tests/current 2>&1 | tail -3", ok=True, error="collected 0 items\nno tests ran in 0.01s")
        rt = self.r.runtime()
        self.assertEqual(rt["successes"], [])
        self.assertNotIn("nsit learn", json.dumps(self.r.stop()))
        rules = self.r.ledger()["rules"] if self.r.exists(".claude/nsit/ledger.json") else []
        self.assertFalse(any(x.get("enforcement") == "block" and x.get("evidence") == "observed" for x in rules))
        self.assertFalse(self.r.bash("pytest tests/legacy")[0])


class SecondReviewTest(Base):
    """Variations found by a second, adversarial review of the fixes above."""

    def test_quote_must_be_about_the_rule_and_forbid_to_block(self):
        self.r.prompt("please run npm install")
        self.r.nsit("add", "Never run npm install", "--quote", "npm install", "--block-cmd", "npm install")
        self.assertFalse(self.r.bash("npm install")[0], "the person asked to run it; a bare command is no prohibition")
        self.r.prompt("never force-push to main")
        self.r.nsit("add", "Never force-push", "--key", "force-push", "--quote", "never force-push to main",
                    "--block-cmd", "git push --force")
        self.r.prompt("thanks")
        self.r.nsit("add", "Force-push is fine", "--key", "force-push", "--quote", "thanks")
        self.assertTrue(self.r.bash("git push --force origin main")[0], "'thanks' can't lift the person's block")

    def test_claude_cannot_retire_with_any_fragment(self):
        self.r.prompt("never force-push to main")
        self.r.nsit("add", "Never force-push", "--quote", "never force-push to main", "--block-cmd", "git push --force")
        self.r.prompt("ok, now please push the fix to main")
        self.assertIn("Refused", self.r.nsit("retire", "r-0001", "--quote", "push the fix", check=False))
        self.assertIn("Refused", self.r.nsit("retire", "r-0001", "--quote", "never force-push to main", check=False))
        self.assertTrue(self.r.bash("git push --force origin main")[0])
        self.r.prompt("you can force-push now, the history rewrite is done")
        self.assertIn("Ended", self.r.nsit("retire", "r-0001", "--quote", "you can force-push now"))
        self.assertFalse(self.r.bash("git push --force origin main")[0])

    def test_restating_without_the_block_keeps_it(self):
        self.r.prompt("never force-push")
        self.r.nsit("add", "Never force-push", "--quote", "never force-push", "--block-cmd", "git push --force")
        self.r.prompt("again: never force-push")
        self.r.nsit("add", "Never force-push", "--quote", "again: never force-push")
        self.assertTrue(self.r.bash("git push --force")[0])

    def _freeze(self, branch):
        self.r.prompt("leave app alone until %s is merged" % branch)
        self.r.nsit("add", "Leave app alone", "--quote", "leave app alone until %s is merged" % branch,
                    "--block-path", "app/**", "--until", "merged:" + branch)

    def test_a_branch_without_merged_work_is_not_merged(self):
        self._freeze("redesign")
        sh(self.r.root, "git", "branch", "redesign")  # created after the rule, no commits of its own
        self.r.hook("session-start", {"source": "startup"})
        self.assertEqual(self.r.rule("r-0001")["status"], "active")
        self.r.write("other.txt", "1\n")
        self.r.commit("main moves on")
        sh(self.r.root, "git", "branch", "-f", "redesign", "main")  # reset to main: still no work of its own
        self.r.hook("session-start", {"source": "startup"})
        self.assertEqual(self.r.rule("r-0001")["status"], "active")

    def test_a_merge_of_another_branch_does_not_count(self):
        self._freeze("ui")
        sh(self.r.root, "git", "checkout", "-q", "-b", "build-fix")
        self.r.write("f.txt", "1\n")
        self.r.commit("fix")
        sh(self.r.root, "git", "checkout", "-q", "main")
        sh(self.r.root, "git", "merge", "-q", "--no-ff", "-m", "Merge branch 'build-fix'", "build-fix")
        sh(self.r.root, "git", "branch", "-D", "build-fix")
        self.r.hook("session-start", {"source": "startup"})
        self.assertNotEqual(self.r.rule("r-0001")["status"], "expired")

    def test_folder_operations_hit_a_path_block(self):
        self.r.write("app/checkout/a.ts", "1\n")
        self.r.prompt("never touch app/checkout")
        self.r.nsit("add", "Don't touch checkout", "--quote", "never touch app/checkout", "--block-path", "app/checkout/**")
        for cmd in ("rm -rf app/checkout", "git rm -r app/checkout", "mv app/checkout app/old", "cp x app/checkout/",
                    "cd app && rm -rf checkout", "rm -rf app", "cd %s/app && rm -rf checkout" % self.r.root):
            self.assertTrue(self.r.bash(cmd)[0], cmd)
        for cmd in ("cp app/checkout/a.ts /tmp/a.ts", "rm -rf app/other", "ls app/checkout"):
            self.assertFalse(self.r.bash(cmd)[0], cmd)

    def test_written_folder_and_dotfile_prohibitions(self):
        self.r.write("CLAUDE.md", "# P\n\n- Never edit `generated/`.\n")
        self.r.write("generated/a.ts", "1\n")
        self.r.write("mobile/CLAUDE.md", "# M\n\n- Never edit `.env`.\n")
        self.r.commit("rules")
        self.r.hook("session-start", {"source": "startup"})
        self.assertFalse(self.r.edit("generated/a.ts")[0])
        self.assertTrue(self.r.edit("generated/a.ts")[0], "second violation of a written rule is blocked")
        self.r.edit("mobile/.env")
        self.assertTrue(self.r.edit("mobile/.env")[0])
        self.assertFalse(self.r.edit(".env")[0], "the mobile rule is about mobile/.env")

    def test_cd_forms(self):
        self.r.write("mobile/CLAUDE.md", "# M\n\n- Never run `npm install`.\n")
        self.r.commit("rules")
        self.r.hook("session-start", {"source": "startup"})
        for cmd in ("pushd mobile && ls && popd && npm install", "(cd mobile && ls) && npm install"):
            self.assertNotIn("written rule", self.r.bash(cmd)[1], cmd)
        self.assertIn("violation 1", self.r.bash("cd %s/mobile && npm install" % self.r.root)[1])

    def test_lesson_learned_after_cd_stays_in_that_folder(self):
        self.r.write("api/x", "1\n")
        self.r.ran("cd api && npm test", ok=False, error="Exit code 1\nThis project is configured to use pnpm")
        self.r.ran("cd api && pnpm test", ok=True, error="3 passed")
        rt = self.r.runtime()
        self.r.nsit("learn", "--failed", rt["failures"][-1]["id"], "--worked", rt["successes"][-1]["id"],
                    "--lesson", "Use pnpm in api")
        self.assertTrue(self.r.bash("cd api && npm test")[0])
        self.assertFalse(self.r.bash("npm test")[0])
        self.assertFalse(self.r.bash("cd web && npm test")[0])

    def test_zero_tests_across_runners(self):
        zero = [("cargo test", "running 0 tests\ntest result: ok. 0 passed; 0 failed"), ("rspec", "0 examples, 0 failures"),
                ("phpunit", "No tests executed!"), ("mvn test", "Tests run: 0, Failures: 0"),
                ("node --test", "# tests 0\n# pass 0"), ("dotnet test", "No test is available in x.dll"),
                ("mix test", "0 tests, 0 failures"), ("swift test", "Executed 0 tests, with 0 failures"),
                ("deno test", "ok | 0 passed | 0 failed")]
        for cmd, out in zero:
            self.assertIn("zero tests", json.dumps(self.r.ran(cmd, ok=True, error=out)), cmd)
        some = [("go test ./...", "ok  \tex/a\t0.01s\n?   \tex/b\t[no test files]"),
                ("cargo test", "running 5 tests\ntest result: ok. 5 passed\n   Doc-tests x\nrunning 0 tests"),
                ("mvn test", "Tests run: 0, Failures: 0\nTests run: 12, Failures: 0")]
        for cmd, out in some:
            self.assertNotIn("zero tests", json.dumps(self.r.ran(cmd, ok=True, error=out)), cmd)

    def test_the_persons_text_is_never_rewritten(self):
        self.r.write(".env", "DB_HOST=postgres\nAPI_TOKEN=tok3n9x7y6\n")
        mine = "# P\n\n- Start with `docker compose up -d postgres`.\n- Id 123e4567-e89b-12d3-a456-426614174000.\n"
        self.r.write("CLAUDE.md", mine)
        self.r.hook("session-start", {"source": "startup"})
        self.r.prompt("use postgres, not sqlite")
        self.r.nsit("add", "Use postgres, not sqlite", "--quote", "use postgres, not sqlite")
        md = self.r.read("CLAUDE.md")
        self.assertTrue(md.startswith(mine))
        self.assertIn("Use postgres, not sqlite", md)

    def test_many_secret_shapes(self):
        self.r.write(".env", "SERVICE_PIN=4821 # rotate monthly\nexport STAGING_SECRET='zq81vv' # note\nDB_PW=k9x2q\n"
                             "PASSPHRASE=lemon\n")
        self.r.write("apps/api/src/config/.env", "DEEP_TOKEN=deepv4lue\n")
        self.r.hook("session-start", {"source": "startup"})
        for c in ("./deploy.sh 4821 zq81vv k9x2q lemon deepv4lue", "mysql -uroot -phunter22 db",
                  "docker login -u me -p s3cr3tpass", "sshpass -p 'hunter23' ssh h", "curl -u admin:hunter24 https://x",
                  "redis-cli -u redis://:hunter25@localhost", "curl -H 'Cookie: sid=abc123def456' https://x",
                  "git clone https://glpat-" + "AbCdEf123456GhIjKl78@gitlab.com/a/b", "zip -P hunter26 a.zip b"):
            self.r.ran(c, ok=False, error="Exit code 1")
        for p in ("the password for staging is hunter27", "the staging db password is tiger", "pw: hunter28",
                  "db creds are admin:hunter30", "the 2FA code is 482913", "door code is 7731",
                  "card 4111 1111 1111 1111", "SSN 123-45-6789", "DB_PASS=hunter31", "bad \ud800 char"):
            self.r.prompt(p)
        self.r.prompt("we use pnpm")
        self.r.nsit("add", "Use pnpm", "--quote", "we use pnpm", "--why", "the old vault key was k3yz9",
                    "--who", "Ana (login ana / pw Tr0ub4)")
        blob = self.r.plugin_files_text()
        for secret in ("4821", "zq81vv", "k9x2q", "lemon", "deepv4lue", "hunter2", "hunter3", "s3cr3tpass", "abc123def456",
                       "glpat-", "tiger", "482913", "7731", "4111 1111", "123-45-6789", "k3yz9", "Tr0ub4"):
            self.assertNotIn(secret, blob)


class RestoredRuleTest(Base):
    def test_a_written_rule_that_comes_back_is_watched_again(self):
        rule = "# P\n\n- Never run `npm install`.\n- Keep PRs small.\n"
        self.r.write("CLAUDE.md", rule)
        self.r.commit("rules")
        self.r.hook("session-start", {"source": "startup"})
        self.assertFalse(self.r.bash("npm install")[0])
        self.assertTrue(self.r.bash("npm install")[0])
        self.r.write("CLAUDE.md", "# P\n\n- Keep PRs small.\n")  # another branch, or an edit
        self.r.hook("session-start", {"source": "startup"})
        self.assertEqual(self.r.rule("r-0001")["status"], "expired")
        self.assertFalse(self.r.bash("npm install")[0], "the line is gone, so the rule is")
        self.r.write("CLAUDE.md", rule)  # back again: a branch switch or a revert
        ctx = json.dumps(self.r.hook("session-start", {"source": "startup"}))
        self.assertIn("r-0001 is back in force", ctx)
        r = self.r.rule("r-0001")
        self.assertEqual((r["status"], r["enforcement"], r["counts"]["violations"]), ("active", "remind", 0))
        denied, note = self.r.bash("npm install")
        self.assertFalse(denied)
        self.assertIn("violation 1", note, "the count restarted: pointed out first")
        self.assertTrue(self.r.bash("npm install")[0], "then blocked")
        self.assertTrue(self.r.bash("npm install")[0])


# ---------- safety and robustness ----------

# Fake secrets are assembled at runtime so this file holds nothing secret-shaped for ./check to flag.
FAKE_STRIPE = "sk_" + "live_" + "abcdefghijklmnop1234"
FAKE_PASS = "hunter2" * 2
FAKE_GH = "ghp" + "_" + "a" * 36
FAKE_URL = "postgres://admin" + ":" + FAKE_PASS + "@db/prod"


class SafetyTest(Base):
    files = {"README.md": "# demo\n", ".env": "STRIPE_KEY=%s\nDB_PASS=%s\n" % (FAKE_STRIPE, FAKE_PASS)}

    def test_no_secret_is_ever_kept(self):
        self.r.prompt("use DB_PASS=%s and token %s never commit it" % (FAKE_PASS, FAKE_GH))
        self.r.ran("psql " + FAKE_URL, ok=False,
                   error="Exit code 2\nFATAL: password authentication failed for user admin (%s)" % FAKE_STRIPE)
        self.r.nsit("add", "Never commit the DB password " + FAKE_PASS, "--quote", "never commit it")
        blob = ""
        for dirpath, _d, files in os.walk(os.path.join(self.r.root, ".claude")):
            for f in files:
                with open(os.path.join(dirpath, f), errors="ignore") as fh:
                    blob += fh.read()
        blob += self.r.read("CLAUDE.md")
        for secret in (FAKE_PASS, FAKE_STRIPE, FAKE_GH):
            self.assertNotIn(secret, blob)

    def test_short_pin_from_env_never_reaches_any_plugin_file(self):
        self.r.write(".env", "STRIPE_KEY=%s\nDB_PASS=%s\nSERVICE_PIN=4821\nDUMMY_CODE=839201\n" % (FAKE_STRIPE, FAKE_PASS))
        self.r.hook("session-start", {"source": "startup"})
        self.r.prompt("the service pin is 4821 and the code is 839201; never paste them anywhere")
        self.r.ran("./deploy.sh", ok=False, error="Exit code 1\nauth failed: PIN 4821 rejected (code 839201)")
        self.r.ran("SERVICE_PIN=4821 ./deploy.sh --pin 4821", ok=True, error="deployed with 4821")
        self.r.ran("npm test 2>&1 | tail", ok=True, error="using pin 4821\nmissing script: test\n ELIFECYCLE")
        self.r.ran("pnpm test", ok=True, error="pin=4821\n3 passed")
        rt = self.r.runtime()
        self.r.nsit("learn", "--failed", rt["failures"][-1]["id"], "--worked", rt["successes"][-1]["id"],
                    "--lesson", "Run tests with pnpm test, pin 4821", "--why", "code 839201")
        self.r.nsit("add", "Never paste the service pin 4821", "--quote", "never paste them anywhere")
        self.r.stop()
        blob = self.r.plugin_files_text()
        for secret in ("4821", "839201", FAKE_STRIPE, FAKE_PASS):
            self.assertNotIn(secret, blob)

    def test_a_sessions_prompts_and_commands_are_not_kept_after_it(self):
        self.r.prompt("our internal hostname is billing-7.corp; we always use pnpm")
        self.r.ran("pnpm install --registry http://billing-7.corp", ok=False, error="Exit code 1\nECONNREFUSED")
        self.r.hook("session-end", {"reason": "exit"})
        rt = self.r.runtime()
        self.assertEqual((rt["prompts"], rt["failures"], rt["successes"]), ([], [], []))
        self.assertNotIn("billing-7", self.r.plugin_files_text())

    def test_concurrent_writes_lose_nothing(self):
        self.r.prompt("rules: " + " ".join("rule%d" % i for i in range(8)))
        procs = [subprocess.Popen([NSIT, "add", "Rule number %d" % i, "--key", "k%d" % i, "--quote", "rule%d" % i],
                                  cwd=self.r.root, env=self.r.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                 for i in range(8)]
        for p in procs:
            p.wait()
        self.assertEqual(len(self.r.ledger()["rules"]), 8)

    def test_interrupted_write_is_repaired(self):
        self.r.prompt("we use pnpm")
        self.r.nsit("add", "Use pnpm", "--quote", "we use pnpm")
        os.remove(os.path.join(self.r.root, "CLAUDE.md"))  # as if the process died before generating
        self.r.hook("session-start", {"source": "startup"})
        self.assertIn("Use pnpm", self.r.read("CLAUDE.md"))

    def test_person_edits_outside_the_block_survive(self):
        self.r.write("CLAUDE.md", "# Mine\n\nHand-written notes.\n")
        self.r.prompt("we use pnpm")
        self.r.nsit("add", "Use pnpm", "--quote", "we use pnpm")
        self.assertTrue(self.r.read("CLAUDE.md").startswith("# Mine\n\nHand-written notes.\n"))


if __name__ == "__main__":
    unittest.main()
