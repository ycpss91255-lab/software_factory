"""只有 admin 可以 gh issue create（#254）；builder 等其他角色一律 deny，換寫法也擋。
「triage」在政策角色裡沒有對應（supervisor 是 lead 的舊別名，不是 triage 角色），對應確認前保守地只放行 admin。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "
CREATE = "gh issue create --label bug --body-file /w/demo_ws/.box/b.md --title t"
DENIED_ROLES = ("coordinator", "lead", "builder", "tester", "reviewer", "researcher", "supervisor")
ALLOWED_ROLES = ("admin",)
# 繞過：換寫法、環境變數前綴、shell -c、gh api 直接 POST
BYPASS = [
    CREATE,
    'gh "issue" create --label bug --title t --body-file b.md',
    "gh   issue    create --label bug --title t --body-file b.md",
    "gh -R o/r issue create --label bug --title t --body-file b.md",
    "gh --repo=o/r issue create --label bug --title t --body-file b.md",
    "env X=1 gh issue create --label bug --title t --body-file b.md",
    "/usr/bin/gh issue create --label bug --title t --body-file b.md",
    "bash -c 'gh issue create --label bug --title t --body-file b.md'",
    "gh api -X POST repos/o/r/issues -f title=t",
    "gh api repos/o/r/issues -f title=t",
    "gh api repos/o/r/issues --input b.json",
]


class IssueCreateTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role, tok=TOK):
        return policy.decide_command(self.pol, role, tok + cmd, CTX, CTX["worktree"])

    def test_builder_and_other_roles_denied_with_reason(self):
        for role in DENIED_ROLES:
            v, why = self.d(CREATE, role)
            with self.subTest(role=role):
                self.assertEqual(v, "deny")
                self.assertIn("gh issue create", why)

    def test_bypass_forms_denied_for_builder(self):
        for cmd in BYPASS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "builder")[0], "deny")

    def test_env_prefix_form_denied(self):
        self.assertEqual(self.d(CREATE, "builder", tok="")[0], "deny")
        self.assertEqual(policy.decide_command(self.pol, "builder", "GH_TOKEN=x " + CREATE, CTX, CTX["worktree"])[0], "deny")

    def test_admin_allowed(self):
        for role in ALLOWED_ROLES:
            with self.subTest(role=role):
                self.assertEqual(self.d(CREATE, role)[0], "allow")

    def test_other_gh_writes_not_affected(self):
        for role in ("builder", "lead", "tester", "reviewer"):
            for cmd in ("gh pr create --title t --body-file b.md", "gh issue comment 5 --body-file b.md",
                        "gh pr comment 3 -b ok", "gh issue view 5", "gh issue list"):
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "allow")


if __name__ == "__main__":
    unittest.main()
