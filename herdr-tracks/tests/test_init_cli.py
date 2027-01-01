import hashlib
import json
import os
import subprocess
import sys
import unittest

from init_helpers import WsCase, snapshot, trust_codex_hooks, trust_home
from test_init_interact_cli import run_pty

TOOL = os.path.join(os.path.dirname(__file__), "..", "init", "init.py")


class CliTest(WsCase):
    def test_last_line_requires_hook_trust_until_all_hooks_are_trusted(self):
        command = f"""cd {self.ws} && codex --no-daemon -c 'project_root_markers=[".herdr-tracks"]'"""
        env = dict(os.environ, HOME=self.home, CODEX_HOME=os.path.join(self.home, ".codex"))
        for stage in ("install", "unchanged_untrusted", "unchanged_trusted"):
            with self.subTest(stage=stage):
                if stage == "unchanged_trusted":
                    trust_codex_hooks(self.home, self.ws)
                result = subprocess.run(
                    [sys.executable, "-I", TOOL, "--ws", self.ws, "--home", self.home,
                     "--only", "ws-harness", "--apply", "--yes"],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                if stage == "unchanged_trusted":
                    self.assertNotIn(command, result.stdout)
                    self.assertNotIn("Trust all", result.stdout)
                else:
                    last = result.stdout.rstrip().splitlines()[-1]
                    self.assertIn(command, last)
                    self.assertRegex(last, r"(?i)trust|信任")
                    self.assertRegex(
                        last,
                        r"(?i)(cannot|can't|blocked|won't|unable|before).{0,30}dispatch"
                        r"|dispatch.{0,30}(blocked|cannot|can't|won't|until|disabled)"
                        r"|(無法|不能|不可|禁止).{0,8}派工|派工.{0,8}(受阻|被擋|遭阻)",
                    )

    def go(self, *args, expect=0, ws=None):
        p = subprocess.run([sys.executable, "-I", TOOL, "--ws", ws or self.ws, "--home", self.home, *args],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, expect, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def test_default_is_dry_run_listing_every_item_and_writes_nothing(self):
        before = snapshot(self.tmp)
        out = self.go(expect=3)
        self.assertEqual(snapshot(self.tmp), before)
        for name in ("trust", "issue-pr-templates"):
            self.assertIn(name, out)
        self.assertIn("dry-run", out)
        self.assertIn("interactive mode", out)

    def test_apply_without_yes_is_refused_with_reason_and_example_and_writes_nothing(self):
        before = snapshot(self.tmp)
        out = self.go("--apply", expect=2)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertIn("consent", out)
        self.assertIn("--apply --yes", out)

    def test_yes_alone_does_not_write(self):
        before = snapshot(self.tmp)
        self.go("--yes", expect=3)
        self.assertEqual(snapshot(self.tmp), before)

    def test_apply_yes_writes_marker_and_second_run_changes_nothing(self):
        rc, output = run_pty(["--ws", self.ws, "--home", self.home, "--only", "trust"], "y\n")
        self.assertEqual(rc, 0, output)
        with open(os.path.join(self.ws, ".herdr-tracks", "init.json"), encoding="utf-8") as f:
            m = json.load(f)
        self.assertEqual(m["items"]["trust"]["state"], "done")
        snap = snapshot(self.tmp)
        out = self.go("--only", "trust", "--apply", "--yes")
        self.assertEqual(snapshot(self.tmp), snap)
        self.assertIn("No changes", out)

    def test_json_output(self):
        d = json.loads(self.go("--json", expect=3))
        self.assertFalse(d["applied"])
        matches = [i for i in d["items"] if i["name"] == "commit-lint-since"]
        self.assertEqual(len(matches), 1, d["items"])
        d["items"].remove(matches[0])
        self.assertEqual([i["name"] for i in d["items"]], ["trust", "issue-pr-templates", "issue-lint-since", "target-repo", "herdr-space",
                                                         "workspace-code", "ws-harness", "status-line", "sandbox-consent", "sandbox-image", "agents-md",
                                                         "role-switch", "role-chain", "same-vendor-override"])

    def test_ws_inside_git_worktree_is_refused(self):
        repo = os.path.join(self.tmp, "repo")
        subprocess.run(["git", "init", "-q", repo], check=True)
        ws = os.path.join(repo, "demo_ws")
        os.makedirs(ws)
        before = snapshot(self.tmp)
        out = self.go("--apply", "--yes", expect=2, ws=ws)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertIn("git", out)

    def test_unknown_item_and_missing_ws_are_errors(self):
        self.go("--only", "zzz", expect=2)
        self.go(expect=2, ws=os.path.join(self.tmp, "nope_ws"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nope_ws")))


class CodexHookTrustHintTest(WsCase):
    def setUp(self):
        super().setUp()
        self.env = dict(os.environ, HOME=self.home, CODEX_HOME=os.path.join(self.home, ".codex"))
        self.hooks = os.path.join(self.ws, ".codex", "hooks.json")
        self.command = f"""cd {self.ws} && codex --no-daemon -c 'project_root_markers=[".herdr-tracks"]'"""

    def apply(self):
        p = subprocess.run([sys.executable, "-I", TOOL, "--ws", self.ws, "--home", self.home,
                            "--only", "ws-harness", "--apply", "--yes"], env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return p.stdout

    def assert_last_line_asks_for_trust(self, out):
        last = out.rstrip().splitlines()[-1]
        self.assertIn(self.command, last)
        self.assertRegex(last, r"(?i)trust|信任")
        self.assertRegex(last, r"(?i)dispatch|派工")

    def test_only_trust_still_reports_untrusted_installed_hooks(self):
        self.apply()
        self.assertTrue(os.path.isfile(self.hooks))
        for trusted in (False, True):
            with self.subTest(trusted=trusted):
                if trusted:
                    trust_home(self.home, self.ws)
                result = subprocess.run(
                    [sys.executable, "-I", TOOL, "--ws", self.ws, "--home", self.home,
                     "--only", "trust", "--apply", "--yes"],
                    env=self.env, capture_output=True, text=True,
                )
                if trusted:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertNotIn(self.command, result.stdout)
                else:
                    self.assert_last_line_asks_for_trust(result.stdout)

    def test_dry_run_of_another_item_ends_with_the_trust_step_only_while_installed_hooks_are_untrusted(self):
        for stage in ("not_installed", "untrusted", "trusted"):
            with self.subTest(stage=stage):
                if stage == "untrusted":
                    self.apply()
                if stage == "trusted":
                    trust_codex_hooks(self.home, self.ws)
                self.assertEqual(os.path.isfile(self.hooks), stage != "not_installed")
                p = subprocess.run([sys.executable, "-I", TOOL, "--ws", self.ws, "--home", self.home,
                                    "--only", "trust"], env=self.env, capture_output=True, text=True)
                self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
                if stage == "untrusted":
                    self.assert_last_line_asks_for_trust(p.stdout)
                else:
                    self.assertNotIn(self.command, p.stdout)

    def test_interactive_run_of_another_item_ends_with_the_trust_step_only_while_installed_hooks_are_untrusted(self):
        args = ["--ws", self.ws, "--home", self.home, "--only", "trust"]
        for stage, typed in (("not_installed", "y\n"), ("untrusted", "n\n"), ("trusted", "")):
            with self.subTest(stage=stage):
                if stage == "untrusted":
                    self.apply()
                if stage == "trusted":
                    trust_codex_hooks(self.home, self.ws)
                self.assertEqual(os.path.isfile(self.hooks), stage != "not_installed")
                rc, out = run_pty(args, typed, env=self.env)
                if stage == "untrusted":
                    self.assert_last_line_asks_for_trust(out)
                else:
                    self.assertEqual(rc, 0, out)
                    self.assertNotIn(self.command, out)

    def install_previous_hooks_trusted_by_the_user(self):
        self.apply()
        with open(self.hooks, encoding="utf-8") as f:
            data = json.load(f)
        data["hooks"]["PreToolUse"][0]["hooks"].pop()
        text = json.dumps(data)
        with open(self.hooks, "w", encoding="utf-8") as f:
            f.write(text)
        manifest = os.path.join(self.ws, ".herdr-tracks", "harness.json")
        with open(manifest, encoding="utf-8") as f:
            recorded = json.load(f)
        digest = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
        recorded["files"][os.path.join(".codex", "hooks.json")]["sha256"] = digest
        with open(manifest, "w", encoding="utf-8") as f:
            json.dump(recorded, f)
        trust_codex_hooks(self.home, self.ws)

    def test_upgrade_adding_a_hook_asks_for_trust_until_the_new_hook_is_trusted(self):
        self.install_previous_hooks_trusted_by_the_user()
        before = snapshot(self.home)
        with open(self.hooks, encoding="utf-8") as f:
            previous = f.read()
        for stage in ("hooks_updated", "unchanged_partly_trusted"):
            with self.subTest(stage=stage):
                out = self.apply()
                with open(self.hooks, encoding="utf-8") as f:
                    self.assertNotEqual(f.read(), previous)
                self.assertEqual(snapshot(self.home), before)
                self.assert_last_line_asks_for_trust(out)
        trust_codex_hooks(self.home, self.ws)
        self.assertNotIn(self.command, self.apply())

    def test_interactive_run_also_ends_with_the_trust_step_until_trusted(self):
        args = ["--ws", self.ws, "--home", self.home, "--only", "ws-harness"]
        for stage, typed in (("install", "y\n"), ("unchanged_untrusted", "")):
            with self.subTest(stage=stage):
                rc, out = run_pty(args, typed, env=self.env)
                self.assertEqual(rc, 0, out)
                self.assertTrue(os.path.isfile(self.hooks), out)
                self.assert_last_line_asks_for_trust(out)
        trust_codex_hooks(self.home, self.ws)
        rc, out = run_pty(args, "", env=self.env)
        self.assertEqual(rc, 0, out)
        self.assertNotIn(self.command, out)


if __name__ == "__main__":
    unittest.main()
