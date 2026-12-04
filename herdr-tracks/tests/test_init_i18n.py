"""init 語系檔（#298）：載入、鍵一致性、預設語系、缺鍵退回 en 並警告、原始碼的鍵都存在。
強制點：兩份語系檔的鍵與 {佔位} 必須一致；繞過測試以臨時語系檔少一鍵／多一鍵，預期被抓到。"""
import io
import os
import re
import tempfile
import unittest

import _paths  # noqa: F401
import english_scope as es
import init_i18n as i18n


def write(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


class CatalogTest(unittest.TestCase):
    def test_both_catalogs_exist_and_are_non_empty(self):
        for lang in ("en", "zh_TW"):
            self.assertTrue(os.path.isfile(os.path.join(i18n.CATALOG_DIR, lang + ".toml")), lang)
            self.assertGreater(len(i18n.load_catalog(lang)), 100, lang)

    def test_key_sets_and_placeholders_match(self):
        self.assertEqual([], i18n.key_problems(i18n.load_catalog("en"), i18n.load_catalog("zh_TW")))

    def test_zh_TW_catalog_is_chinese(self):
        zh = i18n.load_catalog("zh_TW")
        cjk = [k for k, v in zh.items() if es.CJK.search(v)]
        self.assertGreater(len(cjk), len(zh) * 0.8)

    def test_every_literal_key_in_the_source_exists_in_en(self):
        en = i18n.load_catalog("en")
        used = set()
        for p in es.scope_files():
            if p.endswith(".py"):
                with open(p, encoding="utf-8") as f:
                    used |= set(re.findall(r"""\btr\(\s*["']([A-Za-z0-9_.]+)["']""", f.read()))
        self.assertGreater(len(used), 100)
        self.assertEqual([], sorted(used - set(en)))


class KeyProblemsBypassTest(unittest.TestCase):
    def test_bypass_blocked_catalog_missing_one_key(self):
        en = {"a.x": "X {n}", "a.y": "Y"}
        probs = i18n.key_problems(en, {"a.x": "甲 {n}"})
        self.assertTrue(probs)
        self.assertIn("a.y", " ".join(probs))

    def test_bypass_blocked_catalog_with_an_extra_key(self):
        probs = i18n.key_problems({"a.x": "X"}, {"a.x": "甲", "a.z": "多"})
        self.assertIn("a.z", " ".join(probs))

    def test_bypass_blocked_placeholder_mismatch(self):
        probs = i18n.key_problems({"a.x": "X {path}"}, {"a.x": "甲 {pth}"})
        self.assertIn("a.x", " ".join(probs))

    def test_bypass_blocked_on_real_files_with_one_key_removed(self):
        with open(os.path.join(i18n.CATALOG_DIR, "zh_TW.toml"), encoding="utf-8") as f:
            lines = f.read().splitlines(True)
        idx = next(i for i, ln in enumerate(lines) if re.match(r"^[a-z_0-9]+ = ", ln))
        with tempfile.TemporaryDirectory() as d:
            write(d, "zh_TW.toml", "".join(lines[:idx] + lines[idx + 1:]))
            write(d, "en.toml", open(os.path.join(i18n.CATALOG_DIR, "en.toml"), encoding="utf-8").read())
            self.assertTrue(i18n.key_problems(i18n.load_catalog("en", d), i18n.load_catalog("zh_TW", d)))

    def test_identical_catalogs_have_no_problems(self):
        self.assertEqual([], i18n.key_problems({"a.x": "X {n!r}"}, {"a.x": "甲 {n!r}"}))

    def test_flatten_nests_tables_with_dots(self):
        self.assertEqual({"a.b": "x", "c": "y"}, i18n.flatten({"a": {"b": "x"}, "c": "y"}))


class LangSelectionTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.d, ignore_errors=True))

    def lang_of(self, text, env_extra=None):
        p = write(self.d, "c.toml", text)
        err = io.StringIO()
        return i18n.config_lang(p, err=err), err.getvalue()

    def test_default_is_zh_TW_without_config(self):
        self.assertEqual("zh_TW", i18n.current_lang(config=None, env={}))

    def test_default_is_zh_TW_when_init_or_lang_is_absent(self):
        for text in ("", "[forge]\nrepo = 'a/b'\n", "[init]\noutdated = 'warn'\n"):
            self.assertEqual(("zh_TW", ""), self.lang_of(text), text)

    def test_lang_en_and_zh_TW_from_config(self):
        self.assertEqual(("en", ""), self.lang_of('[init]\nlang = "en"\n'))
        self.assertEqual(("zh_TW", ""), self.lang_of('[init]\nlang = "zh_TW"\n'))

    def test_current_lang_reads_the_config_from_HERDR_TRACKS_CONFIG(self):
        p = write(self.d, "c.toml", '[init]\nlang = "en"\n')
        self.assertEqual("en", i18n.current_lang(env={"HERDR_TRACKS_CONFIG": p}))
        self.assertEqual("en", i18n.current_lang(config=p, env={}))

    def test_system_locale_is_never_read(self):
        env = {"LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "LC_MESSAGES": "en_US.UTF-8", "LANGUAGE": "en"}
        self.assertEqual("zh_TW", i18n.current_lang(env=env))

    def test_invalid_lang_warns_on_stderr_and_uses_the_default(self):
        for text in ('[init]\nlang = "fr"\n', "[init]\nlang = 1\n", 'init = "x"\n'):
            lang, err = self.lang_of(text)
            self.assertEqual("zh_TW", lang, text)
            self.assertIn("lang", err, text)

    def test_unreadable_config_uses_the_default(self):
        self.assertEqual("zh_TW", i18n.config_lang(os.path.join(self.d, "missing.toml"), err=io.StringIO()))
        p = write(self.d, "bad.toml", "[[[")
        self.assertEqual("zh_TW", i18n.config_lang(p, err=io.StringIO()))


class TranslateTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.d, ignore_errors=True))
        write(self.d, "en.toml", '[m]\nhello = "Hello {name}"\nonly_en = "Only {n!r}"\nbrace = "{{key, value}}"\n')
        write(self.d, "zh_TW.toml", '[m]\nhello = "你好 {name}"\nbrace = "{{key, value}} 物件"\n')

    def test_formats_with_keywords_in_the_chosen_language(self):
        self.assertEqual("你好 A", i18n.tr("m.hello", _lang="zh_TW", _dir=self.d, name="A"))
        self.assertEqual("Hello A", i18n.tr("m.hello", _lang="en", _dir=self.d, name="A"))

    def test_literal_braces_survive(self):
        self.assertEqual("{key, value}", i18n.tr("m.brace", _lang="en", _dir=self.d))

    def test_missing_key_falls_back_to_en_and_warns_on_stderr(self):
        err = io.StringIO()
        self.assertEqual("Only 'x'", i18n.tr("m.only_en", _lang="zh_TW", _dir=self.d, _err=err, n="x"))
        self.assertIn("m.only_en", err.getvalue())
        self.assertIn("zh_TW", err.getvalue())

    def test_key_missing_everywhere_raises(self):
        with self.assertRaises(KeyError):
            i18n.tr("m.nope", _lang="zh_TW", _dir=self.d, _err=io.StringIO())

    def test_default_language_without_config_is_zh_TW(self):
        old = os.environ.pop("HERDR_TRACKS_CONFIG", None)
        self.addCleanup(lambda: os.environ.__setitem__("HERDR_TRACKS_CONFIG", old) if old is not None else None)
        self.assertEqual("你好 A", i18n.tr("m.hello", _dir=self.d, name="A"))


if __name__ == "__main__":
    unittest.main()
