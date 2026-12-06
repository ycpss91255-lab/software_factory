"""init 框架的文件（#250）：註冊表介面、同意與位置的強制點、init.json 格式、版本檔、放置原則。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class InitDocsTest(unittest.TestCase):
    def test_init_settings_documents_the_framework(self):
        doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md")
        self.assertIn("## init 框架與標記（#250）", doc)
        for needle in ("init/init.py", "dry-run", "--apply --yes", "不覆蓋", "init.register", "init.Item", "check", "question",
                       "apply", "init.Status", "done", "missing", "conflict", "ctx.write_text", "ConsentRequired",
                       "UnsafeLocation", ".herdr-tracks/init.json", "herdr-tracks/VERSION", "completed_at", "損毀", "git 工作樹",
                       "writes_repo", "#251", "#252", "init_items.py"):
            self.assertIn(needle, doc, needle)

    def test_install_points_to_the_framework(self):
        doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", "install.md")
        self.assertIn("## init 框架與標記（#250）", doc)
        for needle in ("init/init.py", "--apply --yes", "init-settings.md"):
            self.assertIn(needle, doc, needle)

    def test_skill_md_lists_it(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "SKILL.md")
        self.assertIn("init/init.py", doc)
        self.assertIn("init.json", doc)


if __name__ == "__main__":
    unittest.main()
