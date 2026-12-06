"""issue team 版面的文件（#271）：team-layout.md 的版面圖與規則，lead.md、coordinator.md、SKILL.md 使用「issue team」用詞。"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class TeamLayoutDocsTest(unittest.TestCase):
    def test_reference_has_ascii_diagram_and_rules(self):
        doc = read("references", "team-layout.md")
        for needle in ("issue team", "lead", "researcher", "builder", "tester", "reviewer-spec", "reviewer-standards",
                       "team-<n>.layout.json", "ensure_slot", "--no-focus", "--ratio", "額外", "警示", "8", "retire",
                       "--machine", "#233", "#247", "policy.default.toml", "pane resize", "i<n>", "損毀", "pane swap"):
            self.assertIn(needle, doc, needle)
        self.assertTrue(re.search(r"[+┌].*[-─]", doc), "需要 ASCII 版面圖")
        self.assertIn("+", doc)
        self.assertGreaterEqual(len(re.findall(r"^\s*\|.*\|\s*$", doc, re.M)), 6)

    def test_reference_records_herdr_measurements_and_limits(self):
        doc = read("references", "team-layout.md")
        for needle in ("0.9.5", "實測", "限制", "原 pane 保留", "不搶焦點"):
            self.assertIn(needle, doc, needle)

    def test_other_docs_use_issue_team_term_and_point_to_reference(self):
        for name in (("references", "lead.md"), ("references", "coordinator.md"), ("SKILL.md",)):
            doc = read(*name)
            self.assertIn("issue team", doc, name)
            self.assertIn("team-layout", doc, name)

    def test_lead_doc_no_longer_tells_agents_to_create_tab_directly(self):
        doc = read("references", "lead.md")
        self.assertNotIn("`herdr tab create --label i<n>`", doc)
        self.assertIn("team_layout.py", doc)

    def test_skill_index_lists_reference(self):
        self.assertIn("references/team-layout.md", read("SKILL.md"))

    def test_policy_default_documents_deny(self):
        p = os.path.join(os.path.dirname(__file__), "..", "policy.default.toml")
        with open(p, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("team_layout.py", txt)


if __name__ == "__main__":
    unittest.main()
