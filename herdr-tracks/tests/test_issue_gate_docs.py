"""issue 格式閘門追加項目的文件（#228 追加）：既有 issue 豁免與 [gates] issue_lint_since、--skip-issue-lint、research 類 Test seams 免填。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class IssueGateDocsTest(unittest.TestCase):
    def test_config_documents_gates_section(self):
        for doc in (read("config.example.toml"), read("skill", "references", "config.md")):
            for needle in ("[gates]", "issue_lint_since", "231"):
                self.assertIn(needle, doc, needle)

    def test_templates_reference_explains_exemption_and_research(self):
        doc = read("skill", "references", "templates.md")
        for needle in ("issue_lint_since", "--issue", "--skip-issue-lint", "--labels", "research", "免填", "既有 issue"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("五個都是必填 textarea（研究類", doc)

    def test_lead_doc_explains_skip_flag_and_research(self):
        doc = read("skill", "references", "lead.md")
        for needle in ("--skip-issue-lint", "issue_lint_since", "同一原因不重複", "research 標籤"):
            self.assertIn(needle, doc, needle)

    def test_coordinator_doc_mentions_passing_the_skip_flag(self):
        self.assertIn("--skip-issue-lint", read("skill", "references", "coordinator.md"))

    def test_gates_and_issue_template_mention_the_exemptions(self):
        self.assertIn("issue_lint_since", read("skill", "references", "gates.md"))
        tpl = read("skill", "templates", "issue.md")
        for needle in ("research", "免填"):
            self.assertIn(needle, tpl, needle)

    def test_research_form_description_says_optional(self):
        self.assertIn("免填", read("skill", "templates", "github", "ISSUE_TEMPLATE", "03-research.yml"))


if __name__ == "__main__":
    unittest.main()
