"""lead 的提示與文件不得叫 agent 自己合併、開 issue（#254）：合併由 lead_run 內部呼叫，開 issue 只有 admin。"""
import os
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import lead  # noqa: E402

REF = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow", "references")


def read(name):
    with open(os.path.join(REF, name), encoding="utf-8") as f:
        return f.read()


class LeadMergeWordingTest(unittest.TestCase):
    def test_fallback_prompt_does_not_tell_lead_to_run_merge_itself(self):
        p = lead.prompt(7, "cfg.toml")
        self.assertIn("lead_run", p)
        self.assertIn("不自己下 gh pr merge", p)
        self.assertNotIn("合併（--merge）、清理", p)

    def test_lead_md_quotes_the_same_prompt_and_explains_merge_path(self):
        doc = read("lead.md")
        self.assertIn("不自己下 gh pr merge", doc)
        self.assertNotIn("合併（--merge）、清理", doc)
        self.assertIn("lead_run", doc[doc.index("所有 agent 都由"):])

    def test_command_prompt_unchanged_and_never_mentions_manual_merge(self):
        p = lead.prompt(7, "cfg.toml", cmd="python3 lead_run.py --issue 7")
        self.assertIn("lead_run.py --issue 7", p)
        self.assertNotIn("gh pr merge", p)


class IssueCreateWordingTest(unittest.TestCase):
    def test_rules_say_only_admin_opens_issues_and_triage_mapping_is_open(self):
        rules = read("rules.md")
        self.assertNotIn("政策角色 `supervisor`）可以開 issue", rules)
        self.assertIn("只有 admin 可以開 issue", rules)
        self.assertIn("triage 角色", rules)
        self.assertIn("待確認", rules)

    def test_boundaries_say_only_admin_opens_issues(self):
        b = read("boundaries.md")
        row = next(ln for ln in b.splitlines() if ln.startswith("| 開 issue |"))
        self.assertIn("只有 admin", row)
        self.assertNotIn("triage（supervisor）", b)
        self.assertNotIn("admin 與 triage（supervisor）", b)


if __name__ == "__main__":
    unittest.main()
