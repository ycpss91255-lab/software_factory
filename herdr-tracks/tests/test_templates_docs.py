"""issue 與 PR 模板的文件（#228）：init 建立模板的章節、gh 實測行為（含未驗證項目）、與 org 標準的關係。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class TemplatesDocsTest(unittest.TestCase):
    def test_init_settings_and_install_have_the_init_templates_section(self):
        for name in ("init-settings.md", "install.md"):
            doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", name)
            self.assertIn("## init 建立 issue 與 PR 模板", doc, name)
            for needle in ("init_templates.py", "--apply", "dry-run", "不覆蓋", "預設分支", "org", "templates.md"):
                self.assertIn(needle, doc, (name, needle))

    def test_templates_reference_records_measured_gh_behaviour(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "templates.md")
        for needle in ("gh issue create --template", "gh pr create", "--body-file", "YAML", "issueTemplates",
                       "is not supported when using", "must provide", "--dry-run", "未驗證", "body_lint.py"):
            self.assertIn(needle, doc, needle)

    def test_templates_reference_states_org_relation_without_applying_it(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "templates.md")
        for needle in ("`.github` repo", "不自行套用", "software_factory", "建議"):
            self.assertIn(needle, doc, needle)

    def test_indexes_link_the_reference(self):
        self.assertIn("references/templates.md", read("..", ".agents", "skills", "tdd-workflow", "SKILL.md"))
        self.assertIn(".agents/skills/tdd-workflow/references/templates.md", read("README.md"))

    def test_gates_doc_mentions_body_lint(self):
        self.assertIn("body_lint.py", read("..", ".agents", "skills", "tdd-workflow", "references", "gates.md"))


if __name__ == "__main__":
    unittest.main()
