"""agent 整組關閉的文件（#233）：收尾順序、例外（blocked、needs-decision、放棄 issue）、退回修正沿用同一個 builder、不做階段性關閉。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class GroupCloseDocsTest(unittest.TestCase):
    def test_cleanup_doc_replaces_stage_close_with_group_close_and_lists_the_order(self):
        doc = read("references", "cleanup.md")
        for needle in ("整組", "不做階段性關閉", "收尾順序", "先關閉", "lead 無法關閉自己", "coordinator", "驗證", "blocked", "needs-decision",
                       "放棄 issue", "--closed-unmerged", "sweep", "--done", "#233"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("階段結果收齊後", doc)

    def test_lead_doc_says_stages_do_not_close_and_fixes_reuse_the_builder(self):
        doc = read("references", "lead.md")
        for needle in ("不關 agent", "沿用同一個 builder", "herdr agent prompt", "agent 已不在", "整組", "#233"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("立即關閉該 agent 的 pane", doc)
        self.assertNotIn("ctx.close_failed", doc)

    def test_coordinator_doc_describes_retention_and_the_resource_column(self):
        doc = read("references", "coordinator.md")
        for needle in ("資源", "保留", "blocked", "needs-decision", "整組", "i<n>` tab", "無殘留", "#233"):
            self.assertIn(needle, doc, needle)

    def test_skill_index_states_the_new_timing(self):
        doc = read("SKILL.md")
        self.assertIn("整組關閉", doc)
        self.assertIn("#233", doc)
        self.assertNotIn("階段結束關閉該階段 agent", doc)


if __name__ == "__main__":
    unittest.main()
