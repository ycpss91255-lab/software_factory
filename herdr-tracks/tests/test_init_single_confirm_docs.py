"""一次確認的文件（#400）：init-settings.md 互動模式章節、install.md 與 SKILL.md 說明預設是一次確認（全部套用？[y/N]），
e 進入逐項流程，數值在同一輪回答，衝突與手動項目不算在全部套用裡。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow-init")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class SingleConfirmDocsTest(unittest.TestCase):
    def test_init_settings_interactive_section_describes_the_single_confirmation(self):
        doc = read("references", "init-settings.md")
        sec = doc.split("## init 互動模式（#275）", 1)[1].split("\n## ", 1)[0]
        for needle in ("#400", "init.interact_all", "全部套用？[y/N]", "`e`", "同一輪", "不算在全部套用", "逐項確認"):
            self.assertIn(needle, sec, needle)

    def test_install_and_skill_describe_the_single_confirmation(self):
        for doc in (read("references", "install.md"), read("SKILL.md")):
            for needle in ("全部套用", "[y/N]", "`e`"):
                self.assertIn(needle, doc, needle)


if __name__ == "__main__":
    unittest.main()
