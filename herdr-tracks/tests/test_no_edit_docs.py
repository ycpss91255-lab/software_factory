"""不得編輯的明文禁令（#224）：rules.md、boundaries.md、SKILL.md、hooks.md 都要寫明，並說明 hook 的安裝與限制。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class NoEditDocsTest(unittest.TestCase):
    def test_each_document_forbids_edit_with_the_commands(self):
        for parts in (("references", "rules.md"), ("references", "boundaries.md"), ("SKILL.md",)):
            doc = read(*parts)
            for needle in ("gh issue edit", "gh pr edit", "--edit-last", "--delete-last", "PATCH", "關閉另開"):
                self.assertIn(needle, doc, (parts, needle))

    def test_labels_status_assignees_are_excluded(self):
        doc = read("references", "rules.md")
        self.assertIn("標籤", doc)
        self.assertIn("指派", doc)

    def test_hooks_doc_covers_no_edit_guard(self):
        doc = read("references", "hooks.md")
        for needle in ("no_edit_guard.py", "fail-closed", "安裝", "限制"):
            self.assertIn(needle, doc, needle)

    def test_boundaries_forbidden_table_lists_edit(self):
        doc = read("references", "boundaries.md")
        self.assertNotIn("`gh pr／issue create／comment／edit／review`", doc)


if __name__ == "__main__":
    unittest.main()
