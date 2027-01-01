import io
import json
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401
import coordinator
import launch_env
import lead_run
import round_restart
from init_helpers import complete_marker, fake_gh_cli, state_file, topic_record
from test_expand import FakeGh, issue
from test_lead_pr_branch import pr
from test_lead_resume import _block, _comment
from test_lead_run import GOOD_ISSUE, unknown_quota
from test_team_close import CFG
from test_wtlayout import GIT_ENV


ISSUE = GOOD_ISSUE + ("\n## Root cause\ndemo.py:12 直接讀取空清單的第一筆資料。\n"
                      "\n## 最小範例\ntests/test_demo.py:8 呼叫 demo([]) 時拋出 IndexError。\n")


def setUpModule():
    fake_gh_cli()


class FirstDispatch(unittest.TestCase):
    branch = "fix/7-demo"

    def setUp(self):
        self.ws = Path(_paths.tmpdir())
        self.home = _paths.tmpdir()
        complete_marker(str(self.ws), home=self.home, lint_since=7)
        unknown_quota(str(self.ws))
        config = self.ws / "c.toml"
        self.args = ["--config", str(config), "--issue", "7", "--slug", "demo",
                     "--branch-type", "fix", "--ws", str(self.ws), "--cwd", str(self.ws)]
        self.effects = []
        self.prs = []
        self.comments = []
        self.src = self.ws / "src"
        origin = _paths.tmpdir()
        for args in (["init", "-q", "--bare", "-b", "agent", origin], ["clone", "-q", origin, str(self.src)]):
            subprocess.run(["git", *args], check=True, env=GIT_ENV, capture_output=True)
        self.in_src("commit", "-qm", "initial", "--allow-empty")
        self.in_src("push", "-q", "origin", "HEAD:agent")
        config.write_text(launch_env.prepare(self, CFG + '\n[coordinator]\nname="coord-main"\n', self.ws), encoding="utf-8")

    def in_src(self, *args):
        subprocess.run(["git", *args], cwd=self.src, check=True, env=GIT_ENV, capture_output=True)

    def command(self, argv, **kwargs):
        return launch_env.commands(self.external, "agent")(argv, **kwargs)

    def external(self, argv, **kwargs):
        cmd = list(map(str, argv))
        if cmd == ["herdr", "agent", "list"] and getattr(self, "offline", False):
            return subprocess.CompletedProcess(argv, 1, "", "offline")
        if cmd[0] == "git":
            return self.git(argv, **kwargs)
        out = ""
        if cmd[:3] == ["gh", "auth", "token"]:
            out = "fake-" + cmd[4]
        elif cmd[:3] == ["gh", "api", "user"]:
            out = "lead-acct"
        elif cmd[:3] == ["gh", "api", "graphql"] and "number=7" in cmd:
            out = FakeGh({7: issue(7, body=ISSUE)})(*cmd[1:])
        elif cmd[:3] == ["gh", "issue", "view"]:
            out = json.dumps(dict(body=ISSUE,labels=[], comments=self.comments))
        elif cmd[:3] == ["gh", "pr", "list"]:
            out = json.dumps(self.prs)
        elif cmd[:3] in (["gh", "issue", "edit"], ["gh", "issue", "comment"],
                         ["gh", "pr", "comment"], ["gh", "label", "create"]):
            self.effects.append(cmd[1:3])
            out = "https://example.invalid/o/r/issues/7#issuecomment-1"
        elif any(arg.endswith("cleanup.py") for arg in cmd):
            self.effects.append("cleanup")
        elif any(arg.endswith("worktree-add.sh") for arg in cmd):
            self.effects.append("worktree")
            return self.git(["git", "worktree", "add", "-q", "-b", self.branch, str(self.ws / "worktree/7/demo")],
                            cwd=self.src, capture_output=True, text=True)
        elif "--task-file" in cmd:
            self.effects.append("agent")
            raise KeyboardInterrupt
        return subprocess.CompletedProcess(argv, 0, out, "")

    git = staticmethod(subprocess.run)

    def existing_branch(self):
        self.in_src("branch", self.branch)

    def handoff(self, role, phase, number):
        body = _comment(_block(role, phase, pr=number))
        self.comments = [{"author": {"login": "bld" if role == "builder" else "tw"}, "body": body}]

    def reaches(self, *effects, dispatch=False):
        self.effects.clear()
        rc, message = self.invoke(dispatch)
        self.assertEqual(self.effects, list(effects), (rc, message))
        return rc

    def test_main_never_exits_1_silently_on_unexpected_exception(self):
        def command(argv, **kwargs):
            if any(str(arg).endswith("worktree-add.sh") for arg in argv):
                raise RuntimeError("boom")
            return self.command(argv, **kwargs)

        self.assertEqual(self.reaches("launch", dispatch=True), 0)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch("subprocess.run", command):
            rc = lead_run.main(self.args, home=self.home)
        self.assertEqual(rc, lead_run.exit_code("blocked"))
        self.assertEqual(json.loads(out.getvalue().splitlines()[0])["status"], "blocked")
        self.assertIn("RuntimeError", err.getvalue())
        self.assertIn(["issue", "comment"], self.effects)

    def test_first_launch_without_conflict_starts_the_team(self):
        self.assertEqual(self.reaches("launch", dispatch=True), 0)
        self.reaches("worktree", "agent")

    def test_first_dispatch_without_conflict_launches_the_lead(self):
        self.assertEqual(self.reaches("launch", dispatch=True), 0)

    def test_rerun_after_interruption_before_any_handoff_continues(self):
        self.assertEqual(self.reaches("launch", dispatch=True), 0)
        self.reaches("worktree", "agent")
        self.assertEqual(self.reaches("launch", dispatch=True), 0)
        self.reaches("agent")

    def test_rerun_with_tester_handoff_and_no_pr_continues(self):
        self.in_src("worktree", "add", "-q", "-b", self.branch, str(self.ws / "worktree/7/demo"))
        self.handoff("tester", "test", None)
        self.assertEqual(self.reaches("launch", dispatch=True), 0)
        self.reaches("agent")

    def test_dispatch_resumes_only_the_pr_recorded_in_local_state(self):
        self.existing_branch()
        self.prs = [pr(12, "OPEN", self.branch)]
        box = str(self.ws / ".box")
        for key in ("rounds", "pending_sync"):
            for number in (9, 12):
                with self.subTest(key=key, number=number):
                    record = dict(pr=number, head=self.prs[0]["headRefOid"])
                    state = {"rounds": {"2": record}} if key == "rounds" else {"pending_sync": record}
                    round_restart.update_state(box, 7, remove=("rounds", "pending_sync"), **state)
                    self.effects.clear()
                    if number == 12:
                        self.assertEqual(self.reaches("launch", dispatch=True), 0)
                    else:
                        self.rejected("#12", dispatch=True)

    def closes_pr_known_from(self, **state):
        self.existing_branch()
        self.prs = [pr(12, "CLOSED", self.branch)]
        round_restart.update_state(str(self.ws / ".box"), 7, **state)
        self.assertEqual(self.reaches("cleanup", "cleanup", ["issue", "comment"]), 0)

    def test_lead_closes_own_closed_pr_recorded_in_rounds(self):
        self.closes_pr_known_from(rounds={"2": {"pr": 12, "head": "abc1234def5678"}})

    def test_lead_closes_own_closed_pr_recorded_in_pending_sync(self):
        self.closes_pr_known_from(pending_sync={"pr": 12, "head": "abc1234def5678"})

    def test_own_closed_pr_still_closes_the_team(self):
        self.existing_branch()
        self.handoff("builder", "build", 12)
        self.prs = [pr(12, "CLOSED", self.branch)]
        self.assertEqual(self.reaches("launch", dispatch=True), 0)
        self.assertEqual(self.reaches("cleanup", "cleanup", ["issue", "comment"]), 0)

    def test_existing_branch_without_pr_is_rejected(self):
        self.existing_branch()
        self.rejected()

    def launch(self, *args, **kwargs):
        self.effects.append("launch")
        return "lead"

    def invoke(self, dispatch=False):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf), patch("subprocess.run", self.command):
            if dispatch:
                topic_record(self.ws, body=ISSUE, comments=self.comments)
                args = ["dispatch", *self.args, "--state", state_file(str(self.ws))]
                rc = coordinator.main(args, launcher=self.launch)
            else:
                try:
                    rc = lead_run.main(self.args, home=self.home)
                except KeyboardInterrupt:
                    rc = 130
        return rc, buf.getvalue()

    def rejected(self, *details, dispatch=False):
        rc, message = self.invoke(dispatch)
        self.assertNotEqual(rc, 0, (message, self.effects))
        self.assertEqual(self.effects, [], message)
        for detail in (self.branch, "--slug", *details):
            self.assertIn(detail, message)

    def rejected_everywhere(self, *details):
        for dispatch in (True, False):
            with self.subTest(dispatch=dispatch):
                self.effects.clear()
                self.rejected(*details, dispatch=dispatch)

    def test_branch_that_only_exists_on_the_remote_is_rejected(self):
        self.in_src("push", "-q", "origin", f"agent:refs/heads/{self.branch}")
        self.rejected_everywhere()

    def test_remote_branch_that_was_never_fetched_is_rejected(self):
        self.in_src("push", "-q", "origin", f"agent:refs/heads/{self.branch}")
        self.in_src("update-ref", "-d", f"refs/remotes/origin/{self.branch}")
        self.rejected_everywhere()

    def test_worktree_of_someone_else_is_not_cleaned_up(self):
        self.in_src("worktree", "add", "-q", "-b", self.branch, str(self.ws / "worktree/7/demo"))
        self.prs = [pr(2824, "CLOSED", self.branch)]
        self.rejected_everywhere("2824")

    def test_old_pr_that_belongs_to_another_issue_is_rejected(self):
        self.prs = [pr(2824, "CLOSED", self.branch, body="Closes #99")]
        self.rejected_everywhere("2824")

    def test_closed_pr_is_rejected_without_local_git_metadata(self):
        git, saved = self.src / ".git", self.ws / "saved-git"
        command = self.command

        def lose_metadata(argv, **kwargs):
            result = command(argv, **kwargs)
            if list(argv[:3]) == ["gh", "api", "-i"] and git.exists():
                git.rename(saved)
            return result

        self.command = lose_metadata
        self.prs = [pr(2824, "CLOSED", self.branch)]
        for dispatch in (True, False):
            with self.subTest(dispatch=dispatch):
                if saved.exists():
                    saved.rename(git)
                self.rejected("2824", dispatch=dispatch)
                self.assertFalse(git.exists())

    def test_unowned_closed_pr_is_rejected(self):
        self.prs = [pr(2824, "CLOSED", self.branch)]
        self.rejected("2824")

    def test_unowned_merged_pr_is_rejected(self):
        self.prs = [pr(2824, "MERGED", self.branch)]
        self.rejected("2824")

    def test_dispatch_rejects_existing_branch_before_launch_but_allows_resume(self):
        self.existing_branch()
        with self.subTest(first=True):
            self.rejected(dispatch=True)
        self.effects.clear()
        self.comments = [{"author": {"login": "bld"}, "body": _comment(_block("builder", "build"))}]
        self.prs = [pr(12, "OPEN", self.branch)]
        rc, message = self.invoke(dispatch=True)
        self.assertEqual(rc, 0, message)
        self.assertEqual(self.effects, ["launch"])

    def test_dispatch_rejects_closed_pr_before_launch(self):
        self.prs = [pr(2824, "CLOSED", self.branch)]
        self.rejected("2824", dispatch=True)

    def test_dispatch_rejects_merged_pr_before_launch(self):
        self.prs = [pr(2824, "MERGED", self.branch)]
        self.rejected("2824", dispatch=True)
