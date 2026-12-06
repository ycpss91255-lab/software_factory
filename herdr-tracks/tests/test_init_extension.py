"""後續 issue 掛入 init 項目的唯一入口（#250）：在自己的模組提供「回傳 Item 清單的函式」，加進 init_items.PROVIDERS；
掛入後 init.items() 與命令列都看得到，不改框架。"""
import contextlib
import io
import os
import unittest

from init_helpers import FakeItem, WsCase, init

DOCS = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md")


class ExtensionPointTest(WsCase):
    def setUp(self):
        super().setUp()
        import init_items
        self.init_items = init_items
        self.saved = list(init_items.PROVIDERS) if hasattr(init_items, "PROVIDERS") else None
        self.addCleanup(self.restore)

    def restore(self):
        if self.saved is not None:
            self.init_items.PROVIDERS[:] = self.saved
        init.reset_registry()

    def test_provider_items_show_up_in_registry_and_cli(self):
        extra = FakeItem("memory-setting").item()
        self.init_items.PROVIDERS.append(lambda: [extra])
        init.reset_registry()
        names = [i.name for i in init.items()]
        self.assertEqual(names[-1], "memory-setting")
        self.assertEqual(names[:2], ["trust", "issue-pr-templates"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = init.main(["--ws", self.ws, "--home", self.home, "--only", "memory-setting"])
        self.assertEqual(rc, 3)          # 無 TTY：只 dry-run 並列待回答清單（#275）
        self.assertIn("memory-setting", out.getvalue())

    def test_provider_with_duplicate_name_is_rejected(self):
        self.init_items.PROVIDERS.append(lambda: [FakeItem("trust").item()])
        init.reset_registry()
        with self.assertRaises(init.InitError):
            init.items()

    def test_docs_name_the_extension_point(self):
        with open(DOCS, encoding="utf-8") as f:
            doc = f.read()
        for needle in ("init_items.PROVIDERS", "reset_registry"):
            self.assertIn(needle, doc, needle)


if __name__ == "__main__":
    unittest.main()
