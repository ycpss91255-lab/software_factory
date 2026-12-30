import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class GroupCloseDocsTest(unittest.TestCase):
    def test_cleanup_doc_lists_the_group_close_order(self):
        doc = read("references", "cleanup.md")
        for needle in ("整組", "收尾順序", "先關閉", "lead 無法關閉自己", "coordinator", "驗證", "blocked", "needs-decision",
                       "放棄 issue", "--closed-unmerged", "sweep", "--done", "#233"):
            self.assertIn(needle, doc, needle)

    def test_lead_doc_says_fixes_reuse_the_builder(self):
        doc = read("references", "lead.md")
        for needle in ("沿用同一個 builder", "herdr agent prompt", "agent 已不在", "整組", "#233"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("ctx.close_failed", doc)

    def test_coordinator_doc_describes_retention_and_the_resource_column(self):
        doc = read("references", "coordinator.md")
        for needle in ("資源", "保留", "blocked", "needs-decision", "整組", "i<n>` tab", "無殘留", "#233"):
            self.assertIn(needle, doc, needle)

    def test_skill_index_states_the_new_timing(self):
        doc = read("SKILL.md")
        self.assertIn("整組關閉", doc)
        self.assertIn("#233", doc)


if __name__ == "__main__":
    unittest.main()
