import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401
import test_cleanup_retry as retry


CLEANUP = Path(__file__).resolve().parents[1] / "use" / "cleanup.py"


class CleanupIssueScopeTest(unittest.TestCase):
    def test_execute_respects_assignment(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory)
            for name, script in {
                "gh": """case "$1" in
auth) echo fake ;;
pr) echo '{"state":"MERGED"}' ;;
issue) echo '{"state":"CLOSED"}' ;;
esac""",
                "herdr": """echo '{"result":{"agents":[],"tabs":[]}}'""",
            }.items():
                tool = ws / name
                tool.write_text("#!/bin/sh\n" + script + "\n")
                tool.chmod(0o700)

            for role, assigned, allowed in [
                ("lead", "1045", True),
                ("coordinator", None, True),
                ("lead", "1046", False),
            ]:
                with self.subTest(role=role, assigned=assigned):
                    env = {"PATH": directory, "HERDR_TRACKS_ROLE": role,
                           "HERDR_TRACKS_WS": directory}
                    if assigned:
                        env["HERDR_TRACKS_ISSUE"] = assigned
                    report = ws / f"{role}-{assigned}.json"
                    result = subprocess.run(
                        [sys.executable, "-I", CLEANUP, "--execute", "--phase", "agents",
                         "--agents-result", report, "--issue", "1045", "--pr", "10",
                         "--repo", "example/project", "--gh-user", "fake", "--ws", ws,
                         "--branch", "fix/1045-guard", "--prune", ws / "prune.sh"],
                        env=env, cwd=ws, capture_output=True, text=True,
                    )
                    if allowed:
                        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                        self.assertFalse(json.loads(result.stdout)["dry_run"])
                        self.assertTrue(report.is_file())
                    else:
                        self.assertNotEqual(result.returncode, 0, result.stdout)
                        self.assertFalse(report.exists())


class LeadPaneCleanupTest(unittest.TestCase):
    def run_cleanup(self, phase, assigned):
        fixture = retry.RetryCleanupTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.git("worktree", "add", "-b", retry.NEW, fixture.new)
        env = {**fixture.env, "HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ISSUE": assigned}
        result = subprocess.run(
            [sys.executable, "-I", CLEANUP, "--execute", "--phase", phase,
             "--issue", "7", "--pr", "12", "--repo", "o/r", "--gh-user", "lead",
             "--ws", fixture.ws, "--branch", retry.NEW, "--prune", retry.PRUNE],
            env=env, cwd=fixture.ws, capture_output=True, text=True,
        )
        return result, (fixture.new / ".git").exists(), fixture.git("branch", "--list", retry.NEW)

    def test_lead_pane_removes_only_its_own_worktree(self):
        for phase in ("rest", "all"):
            with self.subTest(phase=phase, assigned="7"):
                result, kept, branch = self.run_cleanup(phase, "7")
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertFalse(kept)
                self.assertEqual(branch, "")
            with self.subTest(phase=phase, assigned="8"):
                result, kept, branch = self.run_cleanup(phase, "8")
                self.assertTrue(kept, result.stdout)
                self.assertNotEqual(branch, "")
                self.assertNotEqual(result.returncode, 0, result.stdout)
