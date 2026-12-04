"""禁止編輯 issue、PR 內文與標題及留言（#224）：政策 deny 並附理由；標籤、指派、里程碑等仍允許。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "

DENIED = [
    "gh issue edit 5 --body x",
    "gh issue edit 5 -R o/r --title newtitle",
    "gh pr edit 3 -t newtitle",
    "gh pr edit 3 -b newbody",
    "gh issue edit 5 --body-file f.md",
    "gh issue edit 5 -F f.md",
    "gh issue edit 5 --add-label bug --body x",
    "gh issue comment 5 --edit-last -b x",
    "gh pr comment 3 --delete-last",
    "gh api -X PATCH repos/o/r/issues/5 -f body=x",
    "gh api repos/o/r/issues/comments/9 --method DELETE",
    "gh api -X PATCH repos/o/r/pulls/3 -f title=x",
    "gh api -X PATCH repos/o/r/issues/comments/9 -f body=x",
    "gh api graphql -f query='mutation { updateIssue(input: {id: \"x\", body: \"y\"}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { deleteIssueComment(input: {id: \"x\"}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { updatePullRequest(input: {pullRequestId: \"x\", title: \"y\"}) { clientMutationId } }'",
]
ALLOWED = [
    "gh issue edit 5 -R o/r --add-label bug",
    "gh issue edit 5 --remove-label needs-decision",
    "gh issue edit 5 --add-assignee someone",
    "gh pr edit 3 --add-reviewer someone",
    "gh issue edit 5 --milestone m1",
    "gh issue comment 5 --body-file f.md",
    "gh pr comment 3 -b ok",
    "gh issue view 5",
]


class NoEditPolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="lead"):
        return policy.decide_command(self.pol, role, TOK + cmd, CTX, CTX["worktree"])

    def test_edits_of_content_denied_with_reason_for_every_role(self):
        for role in ("lead", "builder", "reviewer", "tester", "admin"):
            for cmd in DENIED:
                v, why = self.d(cmd, role)
                self.assertEqual(v, "deny", (role, cmd))
                self.assertIn("不得編輯", why, (role, cmd))

    def test_labels_assignees_and_new_comments_allowed(self):
        for cmd in ALLOWED:
            self.assertEqual(self.d(cmd)[0], "allow", cmd)

    def test_unknown_edit_flag_not_allowed(self):
        self.assertNotEqual(self.d("gh issue edit 5 --some-new-flag x")[0], "allow")


if __name__ == "__main__":
    unittest.main()
