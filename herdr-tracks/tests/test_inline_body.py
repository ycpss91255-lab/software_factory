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
from test_collapsed_edit_prompt import CTX as GROW_CTX, PANE, LayoutHerdr  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "
AGENT_ROLES = ("coordinator", "lead", "supervisor", "builder", "tester", "test_writer", "reviewer", "researcher")

INLINE = [
    "gh pr comment 3 --body x",
    "gh pr comment 3 --body=x",
    "gh pr comment 3 -b x",
    "gh pr comment 3 -bx",
    "gh issue comment 5 --body 'line1\nline2'",
    "gh pr review 3 --comment --body x",
    "gh pr review 3 -cb x",
    "gh pr review 3 --comment --body",
    "gh pr create --title t --base agent --body x",
    "gh -R o/r issue comment 5 --body x",
    "gh --repo=o/r pr comment 3 -b x",
    'gh issue comment 5 "--body" x',
    "/usr/bin/gh pr comment 3 --body x",
    "bash -c 'gh issue comment 5 --body x'",
    "gh pr review 3 --comment --body \"$(cat <<'EOF'\nline1\nline2\nEOF\n)\"",
    "gh issue comment 5 --body-file -",
    "gh issue comment 5 --body-file=-",
    "gh pr comment 3 -F -",
    "gh pr comment 3 --body-file - <<'EOF'\nline1\nEOF",
]
FILE_FORMS = [
    "gh issue comment 5 --body-file /w/demo_ws/.box/a.comment.md",
    "gh pr comment 3 --body-file=b.md",
    "gh pr comment 3 -F b.md",
    "gh pr review 3 --comment --body-file b.md",
    "gh pr review 3 -c -F b.md",
    "gh pr create --title t -B agent --body-file b.md",
    "gh pr create --title t --base agent -F b.md",
]


class InlineBodyPolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role):
        return policy.decide_command(self.pol, role, TOK + cmd, CTX, CTX["worktree"])

    def test_inline_body_denied_for_every_agent_role_with_body_file_hint(self):
        for role in AGENT_ROLES:
            for cmd in INLINE:
                with self.subTest(role=role, cmd=cmd):
                    v, why = self.d(cmd, role)
                    self.assertEqual(v, "deny", why)
                    self.assertIn("--body-file", why)

    def test_body_file_forms_still_allowed(self):
        for role in ("lead", "builder", "tester", "test_writer", "reviewer"):
            for cmd in FILE_FORMS:
                if role in ("tester", "test_writer", "reviewer") and cmd.startswith("gh pr create"):
                    continue
                with self.subTest(role=role, cmd=cmd):
                    v, why = self.d(cmd, role)
                    if cmd.startswith("gh pr review"):
                        self.assertEqual(v, "deny", why)
                        self.assertIn("post_review.py", why)
                        self.assertEqual(self.d(cmd, "admin")[0], "allow")
                    else:
                        self.assertEqual(v, "allow", why)

    def test_admin_not_restricted(self):
        for cmd in ("gh pr comment 3 --body x", "gh issue comment 5 -b x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "admin")[0], "allow")


Q = "\n  Would you like to run the following command?\n\n  Environment: local\n"
OPTS = ("› 1. Yes, proceed (y)\n"
        "  2. Yes, and don't ask again for commands that start with `GH_TOKEN=$(gh auth token --user\n"
        "     {acct}) gh {sub}` (p)\n"
        "  3. No, and tell Codex what to do differently (esc)\n"
        "  Press enter to confirm or esc to cancel\n")

REVIEW_403 = (Q + "\n  Reason: 以審查帳號送出 PR #479 的 Standards 審查留言\n\n"
              "  $ GH_TOKEN=$(gh auth token --user reviewer-acct) gh pr review 479 --repo o/r --comment --body\n"
              "  '## Standards 審查（standards-r2）\n"
              "  [… 32 lines] ^a view all\n"
              + OPTS.format(acct="reviewer-acct", sub="pr review 479 --repo o/r --comment --body"))

HANDOFF_395 = (Q + "\n  Reason: 以寫測試者帳號在 issue #395 留交接留言\n\n"
               "  $ GH_TOKEN=$(gh auth token --user tester-acct) gh issue comment 395 --repo o/r --body '交接：紅燈\n"
               "  commit 已提交於 fix/395-x，三個行為各一個紅燈。\n"
               "  [… 38 lines] ^a view all\n"
               + OPTS.format(acct="tester-acct", sub="issue comment 395 --repo o/r --body"))


class CollapsedInlineBodyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(approvals, "_sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def run_handle(self, scr, role, agent):
        h = LayoutHerdr(collapsed=scr, full=scr)
        h.calls.clear()
        res = approvals.handle(policy.load(), role, "codex", agent, GROW_CTX, GROW_CTX["worktree"], h,
                               os.path.join(self.tmp, "approvals.jsonl"))
        return h, res

    def test_fixtures_parse_as_collapsed(self):
        for scr in (REVIEW_403, HANDOFF_395):
            p = parse_prompt(scr)
            self.assertEqual((p.get("type"), p.get("collapsed")), ("command", True))

    def test_collapsed_review_with_inline_body_rejected_with_hint(self):
        for scr, role in ((REVIEW_403, "reviewer"), (HANDOFF_395, "test_writer"), (HANDOFF_395, "builder")):
            with self.subTest(role=role):
                h, res = self.run_handle(scr, role, "i403-codex-review-standards")
                self.assertEqual(res["action"], "rejected", res)
                self.assertEqual(h.keys(), [(PANE, "esc")])
                self.assertIn("--body-file", res["basis"])
                h.unchanged(self)


class CollapsedGluedBodyTest(unittest.TestCase):
    def screen(self, line):
        return (Q + "\n  Reason: 送出審查留言\n\n  $ GH_TOKEN=$(gh auth token --user reviewer-acct) " + line + "\n"
                "  [… 32 lines] ^a view all\n" + OPTS.format(acct="reviewer-acct", sub="pr review 479"))

    def test_quote_glued_to_body_flag_still_rejected(self):
        for line in ('gh pr review 479 --repo o/r --comment --body="## Standards 審查',
                     "gh pr review 479 --repo o/r --comment --body='## Standards 審查",
                     'gh issue comment 395 --repo o/r -b"交接：紅燈 commit 已提交',
                     "gh pr review 479 -cb'## Standards 審查"):
            with self.subTest(line=line):
                p = parse_prompt(self.screen(line))
                self.assertTrue(p.get("collapsed"))
                verdict, why, cls, rule = approvals.classify_prompt(policy.load(), "reviewer", p, GROW_CTX,
                                                                    GROW_CTX["worktree"])
                self.assertEqual((verdict, cls), ("reject", "policy"), why)
                self.assertIn("--body-file", why)

    def test_collapsed_body_file_review_rejected_pointing_to_post_review(self):
        p = parse_prompt(self.screen("gh pr review 479 --repo o/r --comment --body-file='/ws/.box/a b.comment.md"))
        self.assertTrue(p.get("collapsed"))
        verdict, why, cls, rule = approvals.classify_prompt(policy.load(), "reviewer", p, GROW_CTX,
                                                            GROW_CTX["worktree"])
        self.assertEqual((verdict, cls), ("reject", "policy"), why)
        self.assertIn("post_review.py", why)


if __name__ == "__main__":
    unittest.main()
