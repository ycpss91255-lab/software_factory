"""文件與政策同步（#295）：rules.md、boundaries.md 不再教 builder 自己拼 credential helper 推送，
改寫 push_branch.py；寫明全套測試指令、隱藏警告的變體與 accept.py --pr 被拒絕，以及被政策擋下時指向政策檔。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class PushDocsTest(unittest.TestCase):
    def test_rules_push_uses_script_not_handmade_helper(self):
        rules = read("references", "rules.md")
        self.assertNotIn("credential.helper='!f()", rules)
        self.assertIn("push_branch.py --config <設定檔> --worktree <worktree>", rules)

    def test_boundaries_lists_push_script_and_new_denies(self):
        b = read("references", "boundaries.md")
        for needle in ("push_branch.py", "credential helper", "GIT_ASKPASS", "-W", "PYTHONWARNINGS",
                       "accept.py --pr", "2>&1", "不要請人手動核准"):
            self.assertIn(needle, b, needle)
        row = next(ln for ln in b.splitlines() if ln.startswith("| 改動 git |"))
        self.assertNotIn("`push`（feature branch）", row)

    def test_lead_doc_says_blocked_points_to_policy_file(self):
        lead = read("references", "lead.md")
        self.assertIn("push_branch.py", lead)
        self.assertIn("policy.default.toml", lead)


if __name__ == "__main__":
    unittest.main()
