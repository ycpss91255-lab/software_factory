"""#127：產出語言由使用者在設定檔指定；機器可讀區塊的鍵名固定英文，不受語言設定影響。"""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import preflight  # noqa: E402
import roles  # noqa: E402
import test_workflow as tw  # noqa: E402


class LoadLanguageTest(unittest.TestCase):
    def test_default_without_config(self):
        self.assertEqual(roles.load_language({}), {"default": "zh-TW", "external": "zh-TW", "internal_owners": []})

    def test_given_values(self):
        out = roles.load_language({"language": {"default": "en", "external": "ja", "internal_owners": ["org1"]}})
        self.assertEqual(out, {"default": "en", "external": "ja", "internal_owners": ["org1"]})

    def test_empty_external_means_default(self):
        self.assertEqual(roles.load_language({"language": {"default": "en", "external": ""}})["external"], "en")

    def test_invalid_tag(self):
        for bad in ("中文", "zh_TW", "x", 5):
            with self.assertRaises(ValueError, msg=bad):
                roles.load_language({"language": {"default": bad}})

    def test_non_list_owners_error(self):
        with self.assertRaises(ValueError):
            roles.load_language({"language": {"internal_owners": "org1"}})


class EffectiveLanguageTest(unittest.TestCase):
    CFG = {"language": {"default": "zh-TW", "external": "en", "internal_owners": ["org1"]}}

    def test_internal_repo_uses_default(self):
        self.assertEqual(roles.effective_language(self.CFG, "org1/repo"), "zh-TW")

    def test_external_repo_uses_external(self):
        self.assertEqual(roles.effective_language(self.CFG, "other/repo"), "en")

    def test_no_internal_owners_never_external(self):
        cfg = {"language": {"default": "zh-TW", "external": "en"}}
        self.assertEqual(roles.effective_language(cfg, "other/repo"), "zh-TW")

    def test_unset_everything_is_zh_tw(self):
        self.assertEqual(roles.effective_language({}, "x/y"), "zh-TW")

    def test_resolve_all_has_language(self):
        out = roles.resolve_all({"forge": {"repo": "other/repo"}, **self.CFG})
        self.assertEqual(out["language"], "en")


class PreflightLanguageTest(unittest.TestCase):
    def _rows(self, cfg):
        rows = []
        preflight.check_language(lambda ok, name, detail="", fix="": rows.append((ok, name, detail, fix)), cfg)
        return rows

    def test_shows_effective_language(self):
        rows = self._rows({"forge": {"repo": "o/r"}, "language": {"default": "en"}})
        self.assertTrue(rows[0][0])
        self.assertIn("en", rows[0][2])

    def test_invalid_fails_with_fix(self):
        rows = self._rows({"language": {"default": "中文"}})
        self.assertFalse(rows[0][0])
        self.assertTrue(rows[0][3])


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class WorkflowLanguageTest(unittest.TestCase):
    def _task(self, language=None):
        cfg = {"forge": {"accounts": tw.ACCTS, "repo": "o/r"}}
        if language:
            cfg["language"] = language
        args = tw.base_args()
        args["resolved"] = roles.resolve_all(cfg)
        rc, out, err = tw.run(args)
        assert rc == 0, (out, err)
        return tw.steps(out)["i7-claude-supervisor"]["task"], out

    def test_default_is_traditional_chinese(self):
        task, _ = self._task()
        self.assertIn("所有 GitHub 文字用繁體中文", task)

    def test_english_setting(self):
        task, _ = self._task({"default": "en"})
        self.assertIn("All GitHub text in English", task)
        self.assertNotIn("所有 GitHub 文字用繁體中文", task)

    def test_unknown_tag_is_used_verbatim(self):
        task, _ = self._task({"default": "fr"})
        self.assertIn("fr", task)

    def test_machine_keys_do_not_depend_on_language(self):
        keys = {}
        for lang in ("zh-TW", "en"):
            _, out = self._task({"default": lang})
            keys[lang] = sorted(out["result"]["plan"]["steps"][0])
        self.assertEqual(keys["zh-TW"], keys["en"])
        self.assertIn("ghUser", keys["en"])


if __name__ == "__main__":
    unittest.main()
