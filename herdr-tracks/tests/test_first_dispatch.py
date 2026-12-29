import io
import json
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401
import lead_run
from init_helpers import complete_marker, fake_gh_login
from test_lead_pr_branch import pr
from test_lead_run import GOOD_ISSUE
from test_team_close import CFG
from test_wtlayout import GIT_ENV


def setUpModule():
    fake_gh_login()


class FirstDispatch(unittest.TestCase):
    branch = "fix/7-demo"

    def setUp(self):
        self.ws = Path(_paths.tmpdir())
        self.home = _paths.tmpdir()
        complete_marker(str(self.ws), home=self.home)
        config = self.ws / "c.toml"
        config.write_text(CFG, encoding="utf-8")
        self.args = ["--config", str(config), "--issue", "7", "--slug", "demo",
                     "--branch-type", "fix", "--ws", str(self.ws), "--cwd", str(self.ws)]
        self.effects = []
        self.prs = []
        self.comments = []

    def command(self, argv, **kwargs):
        cmd = list(map(str, argv))
        if cmd[0] == "git":
            return self.git(argv, **kwargs)
        out = ""
        if cmd[:3] == ["gh", "auth", "token"]:
            out = "fake"
        elif cmd[:3] == ["gh", "api", "user"]:
            out = "lead-acct"
        elif cmd[:3] == ["gh", "issue", "view"]:
            out = json.dumps(dict(body=GOOD_ISSUE, labels=[], comments=self.comments))
        elif cmd[:3] == ["gh", "pr", "list"]:
            out = json.dumps(self.prs)
        elif cmd[:3] in (["gh", "issue", "edit"], ["gh", "issue", "comment"],
                         ["gh", "pr", "comment"], ["gh", "label", "create"]):
            self.effects.append(cmd[1:3])
            out = "https://example.invalid/o/r/issues/7#issuecomment-1"
        elif any(arg.endswith("cleanup.py") for arg in cmd):
            self.effects.append("cleanup")
        return subprocess.CompletedProcess(argv, 0, out, "")

    git = staticmethod(subprocess.run)

    def existing_branch(self):
        src = self.ws / "src"
        subprocess.run(["git", "init", "-q", "-b", "agent", str(src)], check=True)
        subprocess.run(["git", "commit", "-qm", "initial", "--allow-empty"], cwd=src, check=True, env=GIT_ENV)
        subprocess.run(["git", "branch", self.branch], cwd=src, check=True)

    def test_existing_branch_without_pr_is_rejected(self):
        self.existing_branch()
        self.rejected()

    def invoke(self):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf), patch("subprocess.run", self.command):
            rc = lead_run.main(self.args, home=self.home)
        return rc, buf.getvalue()

    def rejected(self, *details):
        rc, message = self.invoke()
        self.assertNotEqual(rc, 0, (message, self.effects))
        self.assertEqual(self.effects, [], message)
        for detail in (self.branch, "--slug", *details):
            self.assertIn(detail, message)

    def test_unowned_closed_pr_is_rejected(self):
        self.prs = [pr(2824, "CLOSED", self.branch)]
        self.rejected("2824")

    def test_unowned_merged_pr_is_rejected(self):
        self.prs = [pr(2824, "MERGED", self.branch)]
        self.rejected("2824")
