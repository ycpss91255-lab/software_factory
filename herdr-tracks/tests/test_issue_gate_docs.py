"""issue 格式閘門追加項目的文件（#228 追加）：既有 issue 豁免與 [gates] issue_lint_since、--skip-issue-lint、research 類 Test seams 免填。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class IssueGateDocsTest(unittest.TestCase):
    def test_config_explains_the_threshold_is_written_by_init_not_the_config_file(self):    # #242：不再是設定檔的 [gates] 鍵
        for doc in (read("config.example.toml"), read("..", ".agents", "skills", "tdd-workflow", "references", "config.md")):
            for needle in ("issue_lint_since", "init", ".herdr-tracks/settings"):
                self.assertIn(needle, doc, needle)
            self.assertNotIn("預設 231", doc)
            self.assertNotIn("# issue_lint_since = 231", doc)

    def test_exemption_docs_cover_seams_default_and_agent_boundary(self):                   # #242
        for rel in (("..", ".agents", "skills", "tdd-workflow", "references", "templates.md"), ("..", ".agents", "skills", "tdd-workflow", "references", "lead.md"), ("..", ".agents", "skills", "tdd-workflow", "references", "gates.md")):
            doc = read(*rel)
            self.assertNotIn("預設 231", doc, rel)
            self.assertIn("issue_lint_since", doc, rel)
        lead = read("..", ".agents", "skills", "tdd-workflow", "references", "lead.md")
        for needle in ("Test seams", "一併豁免", "缺設定", "不豁免", "留言", "lint-exempt"):
            self.assertIn(needle, lead, needle)
        self.assertNotIn("Test seams 檢查仍適用", lead)
        self.assertNotIn("Test seams 檢查仍適用", read("..", ".agents", "skills", "tdd-workflow", "references", "templates.md"))
        init_doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md")
        for needle in ("issue-lint-since", "最大", "加一", "guided.py", "不寫死", "agent"):
            self.assertIn(needle, init_doc, needle)
        bound = read("..", ".agents", "skills", "tdd-workflow", "references", "boundaries.md")
        for needle in (".herdr-tracks", "issue_lint_since"):
            self.assertIn(needle, bound, needle)

    def test_templates_reference_explains_exemption_and_research(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "templates.md")
        for needle in ("issue_lint_since", "--issue", "--skip-issue-lint", "--labels", "research", "免填", "既有 issue"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("五個都是必填 textarea（研究類", doc)

    def test_lead_doc_explains_skip_flag_and_research(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "lead.md")
        for needle in ("--skip-issue-lint", "issue_lint_since", "同一原因不重複", "research 標籤"):
            self.assertIn(needle, doc, needle)

    def test_coordinator_doc_mentions_passing_the_skip_flag(self):
        self.assertIn("--skip-issue-lint", read("..", ".agents", "skills", "tdd-workflow", "references", "coordinator.md"))

    def test_gates_and_issue_template_mention_the_exemptions(self):
        self.assertIn("issue_lint_since", read("..", ".agents", "skills", "tdd-workflow", "references", "gates.md"))
        tpl = read("..", ".agents", "skills", "tdd-workflow", "templates", "issue.md")
        for needle in ("research", "免填"):
            self.assertIn(needle, tpl, needle)

    def test_research_form_description_says_optional(self):
        self.assertIn("免填", read("..", ".agents", "skills", "tdd-workflow-init", "templates", "github", "ISSUE_TEMPLATE", "03-research.yml"))


if __name__ == "__main__":
    unittest.main()
