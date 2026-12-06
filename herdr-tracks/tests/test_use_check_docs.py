"""use 預檢的文件（#251）：preflight.md、SKILL.md 索引、config.md 與範例設定檔同步，預設值與結束碼寫明。"""
import os
import tomllib
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class UseCheckDocsTest(unittest.TestCase):
    def test_preflight_md_documents_the_use_check(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "preflight.md")
        self.assertIn("## use 預檢（#251）", doc)
        sec = doc[doc.index("## use 預檢（#251）"):]
        for needle in ("use_check.py", "init.json", "issue team", "lead_run.py", "coordinator.py", "dispatch", "結束碼 6",
                       "fail-closed", "唯讀", "不重複", "preflight.py", "[init]", "outdated", "warn", "block", "預設",
                       "--apply --yes", "損毀", "缺項", "沒有略過旗標", "--dry-run", "gate"):
            self.assertIn(needle, sec, needle)

    def test_skill_md_indexes_it(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "SKILL.md")
        self.assertIn("use_check.py", doc)
        self.assertIn("use 預檢", doc)
        self.assertIn("references/preflight.md", doc)

    def test_config_docs_and_example_agree_on_default(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "config.md")
        self.assertIn("[init]", doc)
        self.assertIn("outdated", doc)
        self.assertIn("warn", doc)
        ex = read("config.example.toml")
        self.assertIn("[init]", ex)
        self.assertIn('outdated', ex)
        # 範例檔必須仍是合法 TOML，且預設行為（沒啟用 block）與文件一致
        cfg = tomllib.loads(ex)
        self.assertNotEqual(cfg.get("init", {}).get("outdated", "warn"), "block")

    def test_entry_docs_mention_exit_code_6(self):
        for name in ("lead.md", "coordinator.md"):
            doc = read("..", ".agents", "skills", "tdd-workflow", "references", name)
            self.assertIn("use 預檢", doc, name)
            self.assertIn("6", doc, name)

    def test_init_settings_points_to_the_use_check(self):
        doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md")
        self.assertIn("use_check.py", doc)


if __name__ == "__main__":
    unittest.main()
