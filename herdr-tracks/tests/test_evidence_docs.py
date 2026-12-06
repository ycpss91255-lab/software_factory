"""證據記錄在 commit 訊息的文件與 PR 範本（#226）。"""
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class EvidenceDocsTest(unittest.TestCase):
    def test_gates_doc_lists_new_gates_and_drops_old(self):
        doc = read("references", "gates.md")
        for g in ("commit_chain", "description_shas", "commit_table", "commit_messages", "pr_description_format",
                  "evidence_not_in_description"):
            self.assertIn(g, doc, g)
        for old in ("red_green_evidence", "red_green_commit_pair"):
            self.assertNotIn(old, doc, old)

    def test_rules_doc_describes_commit_message_evidence(self):
        doc = read("references", "rules.md")
        for needle in ("Red: <紅 commit SHA>", "Green: <綠 commit SHA>", "commit_lint.py", "commit-red.txt", "建立後不得編輯"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("`## Red evidence`：", doc)
        self.assertNotIn("附紅綠 commit 對與 Red evidence", doc)

    def test_comments_doc_storage_rule_flipped(self):
        doc = read("references", "comments.md")
        self.assertNotIn("| `storage` |", doc)
        self.assertNotIn("PR 描述的 `## Red evidence`", doc)
        self.assertIn("commit 訊息", doc)
        self.assertIn("補充驗證", doc)

    def test_handoff_doc_points_to_commit_messages(self):
        doc = read("references", "handoff.md")
        self.assertNotIn("紅綠證據放 PR 描述", doc)
        self.assertIn("commit 訊息", doc)


class PrTemplateTest(unittest.TestCase):
    def test_pr_template_has_the_five_sections_and_passes_the_format_gate(self):
        tpl = read("templates", "pr.md")
        self.assertIn("Closes #", tpl)
        for title in pr_gates.DESC_SECTIONS:
            self.assertIn("## " + title, tpl, title)
        self.assertIn("不得編輯", tpl)
        res = pr_gates.gate_description_format({"body": tpl})
        self.assertEqual(res["status"], "pass", res["detail"])

    def test_pr_template_has_a_table_row_with_red_green_refactor(self):
        tpl = read("templates", "pr.md")
        self.assertIn("| 行為 | 紅 | 綠 | 整理 |", tpl)


if __name__ == "__main__":
    unittest.main()
