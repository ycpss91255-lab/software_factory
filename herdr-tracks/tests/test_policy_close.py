"""只有 admin 可以關閉 issue 與 PR（#254）：gh pr close、gh issue close 與 gh api 以 state 關閉，其他角色一律 deny。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "
ROLES = ("coordinator", "lead", "builder", "tester", "reviewer", "researcher", "supervisor")
CLOSE = ["gh pr close 3", "gh issue close 5", "gh issue close 5 --reason 'not planned'", "gh pr close 3 --delete-branch"]
BYPASS = [
    'gh "pr" close 3',
    "gh 'issue' close 5",
    "gh   issue    close   5",
    "gh\tpr\tclose 3",
    "gh -R o/r issue close 5",
    "gh --repo o/r pr close 3",
    "env X=1 gh issue close 5",
    "/usr/bin/gh pr close 3",
    "bash -c 'gh issue close 5'",
    "sh -c \"gh pr close 3\"",
    "cd /w/demo_ws/.worktree/feat-1-x && gh pr close 3",
    "git status; gh issue close 5",
]
API = [
    "gh api -X PATCH repos/o/r/issues/5 -f state=closed",
    "gh api repos/o/r/issues/5 --method PATCH -F state=closed",
    "gh api repos/o/r/pulls/3 -f state=closed",
    "gh api repos/o/r/pulls/3 -f 'state=closed'",
    "gh api repos/o/r/issues/5 --raw-field state=closed",
    "gh api repos/o/r/issues/5 -f state=\"closed\"",
    "gh api graphql -f query='mutation { closeIssue(input: {issueId: \"x\"}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { closePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
    "gh api  graphql  -F query='mutation{closeIssue(input:{issueId:\"x\"}){clientMutationId}}'",
]
LEGIT = ["gh issue view 5", "gh pr view 3", "gh issue list", "gh pr checks 3", "gh issue comment 5 --body-file b.md",
         "gh issue edit 5 --add-label bug", "gh api repos/o/r/issues/5"]


class CloseTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role, tok=TOK):
        return policy.decide_command(self.pol, role, tok + cmd, CTX, CTX["worktree"])

    def test_close_denied_for_every_non_admin_role_with_reason(self):
        for role in ROLES:
            for cmd in CLOSE:
                v, why = self.d(cmd, role)
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(v, "deny")
                    self.assertIn("關閉", why)

    def test_bypass_forms_denied(self):
        for role in ("builder", "lead"):
            for cmd in BYPASS:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_close_by_api_state_denied(self):
        for role in ROLES:
            for cmd in API:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_close_without_explicit_account_still_denied(self):
        self.assertEqual(self.d("gh issue close 5", "builder", tok="")[0], "deny")

    def test_admin_may_close_with_gh_command_but_not_by_api(self):
        for cmd in CLOSE:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "admin")[0], "allow")
        for cmd in API:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "admin")[0], "deny")

    def test_read_and_other_writes_not_blocked(self):
        for role in ("builder", "lead", "reviewer"):
            for cmd in LEGIT:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "allow")


if __name__ == "__main__":
    unittest.main()
