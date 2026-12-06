"""Enter 預設的文件（#290）：init-settings.md 互動模式章節與 install.md 的提示格式、explicit_consent 例外、Enter 只在 TTY 生效。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class EnterDefaultDocsTest(unittest.TestCase):
    def test_init_settings_interactive_section_explains_the_enter_default_and_the_exception(self):
        doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md")
        sec = doc.split("## init 互動模式（#275）", 1)[1].split("\n## ", 1)[0]
        for needle in ("[Y/n/s]", "[Y/n]", "Enter 等同 y", "explicit_consent", "agree-non-rootless", "只在 TTY", "亂打", "#290"):
            self.assertIn(needle, sec, needle)
        self.assertNotIn("亂打與只按 Enter 都不算同意", sec)

    def test_install_shows_the_prompt_format(self):
        doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", "install.md")
        for needle in ("[Y/n/s]", "[Y/n]", "Enter", "explicit_consent"):
            self.assertIn(needle, doc, needle)

    def test_guided_doc_mentions_explicit_consent_has_no_default(self):
        doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md")
        self.assertIn("| `explicit_consent` |", doc)


if __name__ == "__main__":
    unittest.main()
