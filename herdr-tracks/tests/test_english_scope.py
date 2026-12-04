"""Init-side scripts must not contain Chinese (#292): scan the scope for CJK characters and fullwidth punctuation."""
import os
import tempfile
import unittest

import _paths  # noqa: F401
import english_scope as es


class EnglishScopeTest(unittest.TestCase):
    def test_scope_has_no_cjk(self):
        hits = es.scan_cjk(es.scope_files())
        self.assertEqual([], [f"{os.path.relpath(p, es.ROOT)}:{n}: {t.strip()[:60]}" for p, n, t in hits[:20]])

    def test_scope_lists_expected_files_by_directory_scan(self):
        names = {os.path.relpath(p, es.ROOT) for p in es.scope_files()}
        for must in ("init/init.py", "init/guided.py", "init/init_items.py", "init/init_templates.py", "init/init_sandbox.py",
                     "shared/init_contract.py", "shared/sandbox.py", "shared/dockerenv.py", "use/use_check.py",
                     "init/init_sandbox_image.py", "shared/sandbox_image.py", "sandbox/Dockerfile.agent", "sandbox/versions.toml"):
            self.assertIn(must, names)

    def test_new_init_file_is_picked_up_automatically(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "init"))
            for rel in es.SCOPE_FILES:
                os.makedirs(os.path.dirname(os.path.join(root, *rel.split("/"))), exist_ok=True)
                open(os.path.join(root, *rel.split("/")), "w").close()
            new = os.path.join(root, "init", "init_brand_new.py")
            open(new, "w").close()
            self.assertIn(new, es.scope_files(root))

    def test_bypass_blocked_chinese_in_temp_file_fails(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.py")
            with open(p, "w", encoding="utf-8") as f:
                f.write('print("ok")\n# 中文註解\n')
            hits = es.scan_cjk([p])
            self.assertEqual([(p, 2)], [(h[0], h[1]) for h in hits])

    def test_bypass_blocked_fullwidth_punctuation_fails(self):
        for ch in ("，", "。", "：", "「", "、", "｜", "（"):
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "x.py")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(f'x = "a{ch}b"\n')
                self.assertTrue(es.scan_cjk([p]), repr(ch))

    def test_plain_english_passes(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.py")
            with open(p, "w", encoding="utf-8") as f:
                f.write('"""English only, with punctuation: , . ( ) | - ..."""\n')
            self.assertEqual([], es.scan_cjk([p]))


if __name__ == "__main__":
    unittest.main()
