"""gh pr edit --base 的文件（#231）：基底不算內容，允許的寫法與仍禁止的旗標要寫明。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class PrEditBaseDocsTest(unittest.TestCase):
    def test_rules_boundaries_and_skill_state_the_base_exception(self):
        for parts in (("references", "rules.md"), ("references", "boundaries.md"), ("SKILL.md",)):
            doc = read(*parts)
            for needle in ("--base", "-B", "基底不算內容"):
                self.assertIn(needle, doc, (parts, needle))

    def test_hooks_doc_lists_base_forms_and_remaining_bans(self):
        doc = read("references", "hooks.md")
        for needle in ("--base", "-B", "gh pr edit", "gh issue edit", "混用", "gh api"):
            self.assertIn(needle, doc, needle)

    def test_boundaries_allow_table_mentions_base(self):
        line = next(l for l in read("references", "boundaries.md").splitlines() if "只限標籤、指派、審查者、專案、里程碑" in l)
        self.assertIn("--base", line)


if __name__ == "__main__":
    unittest.main()
