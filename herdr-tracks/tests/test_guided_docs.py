"""references/init-settings.md 同步（#252）：引導式設定的流程、題目註冊介面、強制點與結束碼；舊的「由 #252 實作」說法要移除。"""
import os
import unittest

HERE = os.path.dirname(__file__)
DOC = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md")
SKILL = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow-init", "SKILL.md")


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


class GuidedDocsTest(unittest.TestCase):
    def test_section_covers_flow_interface_enforcement_and_exit_codes(self):
        doc = read(DOC)
        self.assertIn("## 引導式設定（#252）", doc)
        for needle in ("init/guided.py", "guided.question_item", "guided.Question", "validate", "default", "<ws>/.herdr-tracks/settings/",
                       "HERDR_TRACKS_AGENT", "/skip", "結束碼 3", "不套用預設", "待回答的問題", "TTY", "--json",
                       "guided-demo", "只存在於測試", "init_items.PROVIDERS", "action", "ask", "不覆蓋"):
            self.assertIn(needle, doc, needle)

    def test_stale_not_implemented_wording_is_gone(self):
        doc = read(DOC)
        self.assertNotIn("引導式逐項詢問不在這一版", doc)
        self.assertNotIn("逐題詢問由 #252 實作", doc)

    def test_enforcement_table_names_the_program_enforcement_points(self):
        doc = read(DOC)
        for needle in ("guided.session", "guided.write_answers", "guided.AgentRefused", "guided.NotInteractive"):
            self.assertIn(needle, doc, needle)

    def test_skill_md_points_to_guided_setup(self):
        self.assertIn("guided.py", read(SKILL))


if __name__ == "__main__":
    unittest.main()
