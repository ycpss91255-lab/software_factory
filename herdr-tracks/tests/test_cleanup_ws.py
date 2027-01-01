import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import _paths  # noqa: F401
import cleanup  # noqa: E402
from test_cleanup_integration import PRUNE, git, make_ws  # noqa: E402


class CleanupWorkspaceTest(unittest.TestCase):
    def test_help_explains_workspace_path_and_relative_base(self):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as exit_info:
            cleanup.main(["--help"])
        self.assertEqual(exit_info.exception.code, 0)
        help_text = output.getvalue()
        self.assertNotIn("--ws <name>_ws", help_text)
        for term in ("路徑", "絕對", "相對", r"cwd|目前(?:工作)?目錄|當前(?:工作)?目錄"):
            self.assertRegex(help_text, rf"(?i)--ws\s+(?:(?!--)[\s\S])*(?:{term})")

    def test_relative_workspace_preview_and_missing_path_hint_follow_cwd(self):
        popen = subprocess.Popen

        def launch(cmd, **kwargs):
            if cmd[0] == "gh":
                out = {"auth": "fake", "issue": '{"state":"CLOSED"}',
                       "pr": '{"state":"MERGED","baseRefName":"main","mergeCommit":{"oid":"HEAD"}}'}[cmd[1]]
            elif cmd[0] == "herdr":
                out = '{"result":{"agents":[],"tabs":[]}}'
            else:
                return popen(cmd, **kwargs)
            return Mock(returncode=0, communicate=Mock(return_value=(out, "")))

        def preview(cwd):
            output = io.StringIO()
            with chdir(cwd), redirect_stdout(output), patch("subprocess.Popen", launch):
                rc = cleanup.main(["--issue", "7", "--pr", "12", "--repo", "org/repo",
                                   "--gh-user", "test", "--ws", "other/../demo_ws", "--branch", "feat/7-demo",
                                   "--prune", PRUNE, "--phase", "rest"])
            return rc, json.loads(output.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            ws, src = make_ws(tmp)
            wt = os.path.join(ws, "worktree", "7", "demo")
            git(src, "worktree", "add", "-q", "-b", "feat/7-demo", wt, "main")
            other = Path(tmp, "other")
            other.mkdir()
            (other / "other").mkdir()
            rc, result = preview(tmp)
            self.assertEqual(rc, 0, result)
            item = next(r for r in result["results"] if r["kind"] == "worktree")
            self.assertEqual(item["status"], "preview", item)
            self.assertIn("將刪除", item["output"])
            rc, result = preview(other)
            if "results" in result:
                item = next(r for r in result["results"] if r["kind"] == "worktree")
                self.assertEqual(item["status"], "failed")
                message = item["output"]
            else:
                self.assertNotEqual(rc, 0)
                message = result.get("error") or result.get("reason", "")
            self.assertNotIn(tmp, message)
            self.assertRegex(message, r"(?i)cwd|目前(?:工作)?目錄|當前(?:工作)?目錄")
            self.assertNotIn("other/../demo_ws", message)
            self.assertRegex(message, r"(?<![\w.])src\b")
