import os
import sys
import unittest

import _paths  # noqa: F401
import lead  # noqa: E402

REF = os.path.join(os.path.dirname(__file__), "..", "..", "skills", "tdd-workflow", "references")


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
    def test_rules_limit_issue_creation_to_coordinator_or_admin_and_leave_triage_pending(self):
        rules = read("rules.md")
        self.assertNotIn("政策角色 `supervisor`）可以開 issue", rules)
        self.assertIn("開 issue 由 coordinator 或 admin 處理（政策只對這兩個角色放行", rules)
        self.assertIn("triage 角色", rules)
        self.assertIn("待確認", rules)

    def test_boundaries_limit_issue_creation_to_coordinator_and_admin(self):
        b = read("boundaries.md")
        row = next(ln for ln in b.splitlines() if ln.startswith("| 開 issue |"))
        self.assertIn("| coordinator、admin；builder 等其他角色 deny", row)
        self.assertNotIn("triage（supervisor）", b)
        self.assertNotIn("admin 與 triage（supervisor）", b)


if __name__ == "__main__":
    unittest.main()
