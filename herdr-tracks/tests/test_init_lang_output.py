"""init 介面語系的輸出（#298）：預設（沒設 [init] lang）輸出中文；lang = "en" 時與改動前的英文逐字相同（黃金檔取自改動前的程式）。
按鍵字母（[Y/n/s]、[y/n/s]、[Y/n]、/skip）與 Enter 預設 y 兩語系相同（#291）。互動輸入以假 TTY 代替；CLI 以子程序驗證。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import _paths  # noqa: F401
import english_scope as es
import i18n_scenarios as sc

ROOT = es.ROOT


class LangEnv(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.d, ignore_errors=True))
        old = os.environ.get("HERDR_TRACKS_CONFIG")
        self.addCleanup(lambda: os.environ.__setitem__("HERDR_TRACKS_CONFIG", old) if old is not None
                        else os.environ.pop("HERDR_TRACKS_CONFIG", None))

    def use(self, text):
        p = os.path.join(self.d, "config.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        os.environ["HERDR_TRACKS_CONFIG"] = p
        return p


def golden():
    with open(sc.GOLDEN, encoding="utf-8") as f:
        return json.load(f)


class OutputLangTest(LangEnv):
    def test_lang_en_output_is_identical_to_the_previous_english(self):
        self.use('[init]\nlang = "en"\n')
        got, want = sc.scenarios(), golden()
        self.assertEqual(sorted(want), sorted(got))
        for k in want:
            self.assertEqual(want[k], got[k], k)

    def test_default_output_is_chinese_in_every_scenario(self):
        for text in ("", "[init]\n", '[init]\nlang = "zh_TW"\n'):
            self.use(text)
            got, want = sc.scenarios(), golden()
            for k, v in got.items():
                self.assertNotEqual(want[k], v, (text, k))
                self.assertTrue(es.CJK.search(v), (text, k))

    def test_default_without_any_config_is_chinese(self):
        os.environ.pop("HERDR_TRACKS_CONFIG", None)
        got = sc.scenarios()
        self.assertTrue(es.CJK.search(got["dry_run"]))
        self.assertTrue(es.CJK.search(got["interact"]))

    def test_key_letters_and_enter_default_are_the_same_in_both_languages(self):
        for text in ("", '[init]\nlang = "en"\n'):
            self.use(text)
            out = sc.scenarios()["interact"]
            for token in ("[Y/n/s] > ", "[y/n/s] > ", "[Y/n]", "/skip", "[alpha]", "[beta]", "[pair]"):
                self.assertIn(token, out, (text, token))
            self.assertIn("✓ alpha v1", out, text)        # alpha was written by a bare Enter in both languages


class CliLangTest(LangEnv):
    def run_cli(self, script, *args, config=None):
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_TRACKS_CONFIG", "HERDR_TRACKS_AGENT")}
        env.update(LANG="en_US.UTF-8", LC_ALL="en_US.UTF-8")          # the system locale must not matter
        argv = [sys.executable, "-I", os.path.join(ROOT, "init", script), *args] + (["--config", config] if config else [])
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL, timeout=120)

    def ws(self):
        ws = os.path.join(self.d, "demo_ws")
        os.makedirs(os.path.join(self.d, "home"), exist_ok=True)
        os.makedirs(ws, exist_ok=True)
        return ws

    def test_init_dry_run_is_chinese_by_default_and_english_with_lang_en(self):
        ws = self.ws()
        zh = self.run_cli("init.py", "--ws", ws, "--home", os.path.join(self.d, "home"))
        self.assertIn(zh.returncode, (0, 3), zh.stderr)
        self.assertTrue(es.CJK.search(zh.stdout), zh.stdout[:300])
        self.assertNotIn("This is a dry-run", zh.stdout)
        cfg = self.use('[init]\nlang = "en"\n')
        en = self.run_cli("init.py", "--ws", ws, "--home", os.path.join(self.d, "home"), config=cfg)
        self.assertEqual(zh.returncode, en.returncode)
        self.assertIn("This is a dry-run; nothing was written.", en.stdout)
        self.assertFalse(es.CJK.search(en.stdout.replace("→", "")), en.stdout[:300])

    def test_init_help_follows_the_config_language(self):
        zh = self.run_cli("init.py", "--help")
        self.assertTrue(es.CJK.search(zh.stdout))
        cfg = self.use('[init]\nlang = "en"\n')
        en = self.run_cli("init.py", "--help", config=cfg)
        self.assertIn("workspace root", en.stdout)
        self.assertFalse(es.CJK.search(en.stdout))

    def test_init_errors_are_chinese_by_default(self):
        zh = self.run_cli("init.py", "--ws", os.path.join(self.d, "missing"))
        self.assertEqual(2, zh.returncode)
        self.assertTrue(es.CJK.search(zh.stderr), zh.stderr)

    def test_init_launch_follows_its_config_language(self):
        ws = self.ws()
        cfg = self.use('[init]\nlang = "en"\n')
        en = self.run_cli("init_launch.py", "--ws", "bad\tws", config=cfg)
        self.assertEqual(2, en.returncode)
        self.assertIn("must not contain line breaks", en.stderr)
        zh = self.run_cli("init_launch.py", "--ws", "bad\tws")
        self.assertEqual(2, zh.returncode)
        self.assertTrue(es.CJK.search(zh.stderr), zh.stderr)
        ok = self.run_cli("init_launch.py", "--ws", ws)
        self.assertEqual(0, ok.returncode)
        self.assertFalse(es.CJK.search(ok.stdout))          # --print stdout is only the command line


if __name__ == "__main__":
    unittest.main()
