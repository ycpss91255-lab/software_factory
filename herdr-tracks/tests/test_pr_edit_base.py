"""gh pr edit --base（基底不算內容）放行，其他編輯旗標維持禁止（#231）：no_edit_guard hook 與政策檔一致。以子行程餵 hook、以政策判定，不連 GitHub。"""
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import policy  # noqa: E402
from test_no_edit_guard import run_hook  # noqa: E402
from test_policy_no_edit import CTX, TOK  # noqa: E402

BASE_ALLOWED = [
    "gh pr edit 3 --base agent",
    "gh pr edit 3 --base=agent",
    "gh pr edit 3 -B agent",
    "gh pr edit 3 -R o/r --base feat/228-init-templates",
    "gh pr edit 3 -B release/1.2 --add-label bug",
    "gh pr edit https://github.com/o/r/pull/3 --base agent",
]
BASE_MIXED_DENIED = [
    "gh pr edit 3 --base agent --title newtitle",
    "gh pr edit 3 --base agent -t newtitle",
    "gh pr edit 3 -B agent --body x",
    "gh pr edit 3 -B agent -b x",
    "gh pr edit 3 --base=agent --body-file f.md",
    "gh pr edit 3 --base agent -F f.md",
    "gh pr edit 3 --base agent --some-new-flag y",
    "gh pr edit 3 --body x --base agent",
]
BASE_NOT_ALLOWED = [
    "gh issue edit 5 --base agent",   # issue 沒有基底
    "gh api -X PATCH repos/o/r/pulls/3 -f base=agent",   # 改基底只走 gh pr edit --base
]


class GuardBaseTest(unittest.TestCase):
    def test_base_forms_pass_the_hook(self):
        for cmd in BASE_ALLOWED:
            self.assertEqual(run_hook(cmd)[0], 0, cmd)

    def test_base_mixed_with_content_flags_still_blocked(self):
        for cmd in BASE_MIXED_DENIED:
            rc, err = run_hook(cmd)
            self.assertEqual(rc, 2, cmd)
            self.assertIn("不得編輯", err, cmd)

    def test_issue_edit_base_and_api_patch_still_blocked(self):
        for cmd in BASE_NOT_ALLOWED:
            self.assertEqual(run_hook(cmd)[0], 2, cmd)

    def test_wrapped_forms_follow_the_same_rule(self):
        self.assertEqual(run_hook("bash -c 'gh pr edit 3 --base agent'")[0], 0)
        self.assertEqual(run_hook("bash -c 'gh pr edit 3 --base agent --title x'")[0], 2)
        self.assertEqual(run_hook("git fetch && gh pr edit 3 --base agent && gh issue edit 5 --body x")[0], 2)


class PolicyBaseTest(unittest.TestCase):
    ROLES = ("lead", "builder", "reviewer", "tester", "admin")

    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role):
        return policy.decide_command(self.pol, role, TOK + cmd, CTX, CTX["worktree"])

    def test_base_forms_allowed_for_every_role(self):
        for role in self.ROLES:
            for cmd in BASE_ALLOWED:
                self.assertEqual(self.d(cmd, role)[0], "allow", (role, cmd))

    def test_base_mixed_with_content_flags_not_allowed(self):
        for role in self.ROLES:
            for cmd in BASE_MIXED_DENIED:
                self.assertNotEqual(self.d(cmd, role)[0], "allow", (role, cmd))

    def test_content_flags_with_base_are_denied_with_the_edit_reason(self):
        for cmd in ("gh pr edit 3 --base agent --title newtitle", "gh pr edit 3 -B agent -b x", "gh pr edit 3 --base agent --body-file f.md"):
            v, why = self.d(cmd, "lead")
            self.assertEqual(v, "deny", cmd)
            self.assertIn("不得編輯", why, cmd)

    def test_issue_edit_base_and_api_patch_not_allowed(self):
        for cmd in BASE_NOT_ALLOWED:
            self.assertNotEqual(self.d(cmd, "lead")[0], "allow", cmd)

    def test_existing_label_assignee_forms_unchanged(self):
        self.assertEqual(self.d("gh issue edit 5 -R o/r --add-label bug", "lead")[0], "allow")
        self.assertEqual(self.d("gh pr edit 3 --add-reviewer someone", "lead")[0], "allow")


if __name__ == "__main__":
    unittest.main()
