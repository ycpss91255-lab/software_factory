import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import herdr_drive as hd  # noqa: E402

HOOK = os.path.join(HERE, "..", "hooks", "gh_explicit_account.py")


def hook(command, agent=True, token_env=True, tool="Bash"):
    env = {k: v for k, v in os.environ.items() if k not in ("HERDR_TRACKS_AGENT", "GH_TOKEN")}
    if agent:
        env["HERDR_TRACKS_AGENT"] = "1"
    if token_env:
        env["GH_TOKEN"] = "fake"
    p = subprocess.run([sys.executable, "-I", HOOK], input=json.dumps({"tool_name": tool, "tool_input": {"command": command}}),
                       capture_output=True, text=True, env=env)
    return p.returncode, p.stderr


class HookTest(unittest.TestCase):
    def test_agent_pane_without_token_is_blocked_with_fix(self):
        rc, err = hook("gh pr view 3", token_env=False)
        self.assertEqual(rc, 2)
        self.assertIn("GH_TOKEN=$(gh auth token --user", err)

    def test_command_with_token_passes(self):
        self.assertEqual(hook("GH_TOKEN=$(gh auth token --user a) gh pr view 3", token_env=False)[0], 0)

    def test_exported_token_in_same_command_passes(self):
        self.assertEqual(hook("export GH_TOKEN=$(gh auth token --user a); gh api repos/o/r", token_env=False)[0], 0)

    def test_token_from_pane_environment_passes(self):
        self.assertEqual(hook("gh pr view 3", token_env=True)[0], 0)

    def test_unsetting_token_is_blocked(self):
        for cmd in ("env -u GH_TOKEN gh pr view 3", "unset GH_TOKEN; gh pr view 3", "GH_TOKEN= gh pr view 3"):
            self.assertEqual(hook(cmd, token_env=True)[0], 2, cmd)

    def test_non_agent_pane_unaffected(self):
        self.assertEqual(hook("gh pr view 3", agent=False, token_env=False)[0], 0)

    def test_auth_and_version_and_non_gh_pass(self):
        for cmd in ("gh auth token --user a", "gh --version", "git status", "echo gh is great", "ls"):
            self.assertEqual(hook(cmd, token_env=False)[0], 0, cmd)

    def test_chained_second_gh_without_token_blocked(self):
        self.assertEqual(hook("git fetch && gh pr list", token_env=False)[0], 2)

    def test_non_bash_tool_ignored(self):
        self.assertEqual(hook("gh pr view 3", token_env=False, tool="Read")[0], 0)

    def test_bad_input_fails_open(self):
        env = {**os.environ, "HERDR_TRACKS_AGENT": "1"}
        p = subprocess.run([sys.executable, "-I", HOOK], input="not json", capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0)


class PaneInitTest(unittest.TestCase):
    def test_local_marks_agent_pane_and_sets_token(self):
        c = hd.pane_init_cmd("acct", "<workdir>", remote=False)
        self.assertIn("HERDR_TRACKS_AGENT=1", c)
        self.assertIn("GH_TOKEN=$(gh auth token --user acct)", c)

    def test_remote_powershell_marks_agent_pane(self):
        c = hd.pane_init_cmd("acct", "<workdir>", remote=True)
        self.assertIn("$env:HERDR_TRACKS_AGENT=1", c)
        self.assertIn("$env:GH_TOKEN=(gh auth token --user acct)", c)


if __name__ == "__main__":
    unittest.main()
