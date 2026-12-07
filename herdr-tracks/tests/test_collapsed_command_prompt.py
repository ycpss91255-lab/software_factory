import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
sys.path.insert(0, HERE)
import approvals  # noqa: E402
import policy  # noqa: E402
from approval_prompt import parse_prompt  # noqa: E402
from test_collapsed_edit_prompt import AGENT, CTX as GROW_CTX, PANE, LayoutHerdr  # noqa: E402

Q = "\n  Would you like to run the following command?\n\n  Environment: local\n"
OPTS_GIT = ("› 1. Yes, proceed (y)\n"
            "  2. Yes, and don't ask again for commands that start with `git add herdr-tracks/tests/\n"
            "     test_a.py` (p)\n"
            "  Press enter to confirm or esc to cancel\n")
OPTS_GH = ("› 1. Yes, proceed (y)\n"
           "  2. Yes, and don't ask again for commands that start with `GH_TOKEN=$(gh auth token --user\n"
           "     tester-acct) gh issue view 395 --repo o/r --comments`\n"
           "  Press enter to confirm or esc to cancel\n")
REASON_GIT = "  Reason: 允許在 issue #395 的 Git worktree 暫存這個紅燈測試嗎？沙箱將 Git index\n"
REASON_GH = "  Reason: 允許使用指定 tester 帳號讀取 GitHub issue #395 與全部留言嗎？\n"
FOLD8 = "  [… 8 lines] ^a view all\n"

GIT_H9 = Q + FOLD8 + OPTS_GIT
GIT_H10 = Q + "\n" + FOLD8 + OPTS_GIT
GIT_H11 = Q + "\n" + REASON_GIT + FOLD8 + OPTS_GIT
GH_H10 = Q + "\n" + FOLD8 + OPTS_GH
GH_H11 = Q + "\n" + REASON_GH + FOLD8 + OPTS_GH

LONG_HEAD = ("\n  Reason: 允許暫存測試嗎？\n\n"
             "  $ git add herdr-tracks/tests/test_a.py && git status --short && git diff --cached --stat\n")
LONG_H13 = Q + LONG_HEAD + "  [… 10 lines] ^a view all\n" + OPTS_GIT
LONG_H15 = (Q + LONG_HEAD
            + "  && git log --oneline -1 && git status --short herdr-tracks/tests && git diff --cached\n"
            + "  --name-only && git log -1 --format=%H && git rev-parse --abbrev-ref HEAD && git status\n"
            + "  --short\n" + OPTS_GIT)
LONG_CMD = ("git add herdr-tracks/tests/test_a.py && git status --short && git diff --cached --stat"
            " && git log --oneline -1 && git status --short herdr-tracks/tests && git diff --cached"
            " --name-only && git log -1 --format=%H && git rev-parse --abbrev-ref HEAD && git status --short")

FULL = ("\n• Running git add herdr-tracks/tests/test_a.py\n\n" + Q + "\n" + REASON_GIT
        + "  掛載為唯讀。\n\n  $ git add herdr-tracks/tests/test_a.py\n\n\n"
        + "› 1. Yes, proceed (y)\n"
        + "  2. Yes, and don't ask again for commands that start with `git add herdr-tracks/tests/\n"
        + "     test_a.py` (p)\n"
        + "  3. No, and tell Codex what to do differently (esc)\n\n"
        + "  Press enter to confirm or esc to cancel\n")


class ParseCollapsedCommandTest(unittest.TestCase):
    def test_reason_collapse_hides_command_line(self):
        for name, scr in (("git h9", GIT_H9), ("git h10", GIT_H10), ("git h11", GIT_H11),
                          ("gh h10", GH_H10), ("gh h11", GH_H11)):
            p = parse_prompt(scr)
            self.assertEqual(p.get("type"), "command", name)
            self.assertTrue(p.get("collapsed"), name)
            self.assertEqual(p.get("command"), "", name)

    def test_collapse_after_command_line_is_not_glued_into_command(self):
        p = parse_prompt(LONG_H13)
        self.assertEqual(p.get("type"), "command")
        self.assertTrue(p.get("collapsed"))
        self.assertEqual(p.get("command"), "")

    def test_full_prompt_with_reason_still_parses(self):
        p = parse_prompt(FULL)
        self.assertEqual(p, {"type": "command", "command": "git add herdr-tracks/tests/test_a.py"})

    def test_long_uncollapsed_command_still_joined(self):
        p = parse_prompt(LONG_H15)
        self.assertEqual(p, {"type": "command", "command": LONG_CMD})


class ClassifyCollapsedCommandTest(unittest.TestCase):
    def setUp(self):
        self.ctx = {"worktree": "/ws/worktree/9/demo", "box": "/ws/.box", "ws": "/ws"}

    def test_collapsed_command_escalates_without_key(self):
        for scr in (GIT_H11, GH_H10, LONG_H13):
            for role in ("test_writer", "builder"):
                verdict, why, cls, rule = approvals.classify_prompt(policy.load(), role, parse_prompt(scr), self.ctx,
                                                                    "/ws/worktree/9/demo")
                self.assertEqual((verdict, cls, rule), ("escalate", "major", "collapsed"), (role, why))
                self.assertIn("收合", why)

    def test_visible_part_cut_inside_substitution_still_escalates(self):
        scr = (Q + "\n" + REASON_GH + "\n  $ GH_TOKEN=$(gh auth token --user\n  [… 9 lines] ^a view all\n" + OPTS_GH)
        verdict, why, cls, rule = approvals.classify_prompt(policy.load(), "test_writer", parse_prompt(scr), self.ctx,
                                                            "/ws/worktree/9/demo")
        self.assertEqual((verdict, rule), ("escalate", "collapsed"), why)


class GrowAndReadCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(approvals, "_sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def run_handle(self, herdr, role):
        return approvals.handle(policy.load(), role, "codex", AGENT, GROW_CTX,
                                GROW_CTX["worktree"], herdr, os.path.join(self.tmp, "approvals-395.jsonl"))

    def test_collapsed_command_grown_then_policy_approves(self):
        for scr in (GIT_H9, GIT_H10, GIT_H11):
            h = LayoutHerdr(collapsed=scr, full=FULL)
            res = self.run_handle(h, "test_writer")
            self.assertEqual(res["action"], "approved", res)
            self.assertEqual(h.keys(), [(PANE, "y")])
            self.assertIn("git add herdr-tracks/tests/test_a.py", res["target"])
            h.unchanged(self)

    def test_collapsed_command_grown_then_policy_denies(self):
        full = FULL.replace("$ git add herdr-tracks/tests/test_a.py", "$ git commit -m x")
        h = LayoutHerdr(collapsed=GIT_H10, full=full)
        res = self.run_handle(h, "builder")
        self.assertEqual(res["action"], "rejected", res)
        self.assertEqual(h.keys(), [(PANE, "esc")])
        self.assertIn("commit_tdd.py", res["basis"])
        h.unchanged(self)

    def test_still_collapsed_after_growth_escalates_without_keys(self):
        h = LayoutHerdr(collapsed=GIT_H10, full=GIT_H11)
        res = self.run_handle(h, "test_writer")
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])
        h.unchanged(self)


if __name__ == "__main__":
    unittest.main()
