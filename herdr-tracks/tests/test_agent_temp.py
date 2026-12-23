import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_lead_run import make


APP = Path(__file__).resolve().parents[1]
NAME = "i7-codex-builder"


class AgentTempTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.box = self.ws / ".box"
        self.temp = self.box / "tmp" / "7" / NAME
        self.temp.mkdir(parents=True)
        self.tree = self.ws / "worktree/7/demo"
        self.tree.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=self.tree, check=True)
        self.probe = self.tree / "probe_tmp.py"
        self.probe.write_bytes(b"probe")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        self.agent = dict(self.env, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ISSUE="7",
                          HERDR_TRACKS_AGENT_NAME=NAME, HERDR_TRACKS_WS=str(self.ws))

    def check_hook(self, command, expected, user=False):
        data = dict(tool_name="Bash", cwd=str(self.tree), tool_input=dict(command=command))
        result = subprocess.run(
            [sys.executable, "-I", APP / "hooks/gh_explicit_account.py"],
            input=json.dumps(data), cwd=self.tree, env=self.env if user else self.agent,
            text=True, capture_output=True)
        if expected == "deny" and result.returncode == 2:
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout or "{}").get("hookSpecificOutput", {})
        self.assertEqual(output.get("permissionDecision"), expected)
        return output["permissionDecisionReason"]

    def test_worktree_removal_guidance(self):
        command = "rm probe_tmp.py"
        self.check_hook(command, "ask", user=True)
        reason = self.check_hook(command, "deny")
        self.assertIn(str(self.temp), reason)
        self.assertIn("move_temp.py", reason)
        self.assertIn("probe_tmp.py", reason)
        subprocess.run(["git", "add", self.probe.name], cwd=self.tree, check=True)
        self.check_hook(command, "deny")

    def test_agent_temp_boundary(self):
        repo = self.temp / "scratch"
        subprocess.run(["git", "init", "-q", repo], check=True)
        other = self.temp.with_name("i7-claude-tester")
        other.mkdir()
        (other / "data").touch()
        link = self.temp / "escape"
        link.symlink_to(other, target_is_directory=True)
        for command, decision in [
            (f"rm -rf {repo}", "allow"),
            (f"rm {link}/data", "deny"),
            (f"rm -rf {other}", "deny"),
            (f"rm -rf {repo} {self.probe}", "deny"),
        ]:
            with self.subTest(command=command):
                self.check_hook(command, decision)
