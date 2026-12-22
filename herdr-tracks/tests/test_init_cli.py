import json
import os
import subprocess
import sys
import unittest

from init_helpers import WsCase, snapshot, trust_codex_hooks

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
        self.go("--only", "trust", "--apply", "--yes")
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
        self.assertEqual([i["name"] for i in d["items"]], ["trust", "issue-pr-templates", "issue-lint-since", "target-repo", "herdr-space",
                                                         "workspace-code", "ws-harness", "sandbox-consent", "sandbox-image", "agents-md",
                                                         "role-chain", "same-vendor-override"])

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


if __name__ == "__main__":
    unittest.main()
