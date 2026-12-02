"""#161：預檢唯讀顯示操作邊界政策，並檢查必要的 hook 已安裝（只讀，不修改任何設定）。"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402

NAME = "操作邊界政策"
HOOK = "必要 hook：gh_explicit_account.py"


def rows_of(cfg=None, settings=()):
    rows = []
    preflight.check_policy(lambda *r: rows.append(r), cfg or {}, list(settings))
    return {r[1]: r for r in rows}


class PolicyCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def settings(self, command):
        p = os.path.join(self.tmp.name, "settings.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": command}]}]}}, f)
        return p

    def test_shows_default_policy_summary(self):
        r = rows_of()[NAME]
        self.assertTrue(r[0])
        self.assertIn("allow", r[2])

    def test_hook_installed_passes(self):
        s = self.settings("python3 -I /x/herdr-tracks/hooks/gh_explicit_account.py")
        self.assertTrue(rows_of(settings=[s])[HOOK][0])

    def test_hook_missing_fails_with_fix(self):
        r = rows_of(settings=[self.settings("echo other")])[HOOK]
        self.assertFalse(r[0])
        self.assertIn("hooks.md", r[3])

    def test_no_settings_file_means_missing(self):
        self.assertFalse(rows_of(settings=[os.path.join(self.tmp.name, "nope.json")])[HOOK][0])

    def test_broken_policy_file_fails(self):
        bad = os.path.join(self.tmp.name, "bad.toml")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("version = 9\n")
        r = rows_of({"policy": {"file": bad}})[NAME]
        self.assertFalse(r[0])
        self.assertIn("版本", r[2])

    def test_check_is_read_only(self):
        s = self.settings("echo other")
        before = open(s, encoding="utf-8").read()
        rows_of(settings=[s])
        self.assertEqual(open(s, encoding="utf-8").read(), before)

    def test_collect_includes_policy_rows(self):
        cfg = {"roles": {"coding": "codex"}}
        rows = preflight.collect(cfg, run=lambda c, **k: (1, "", ""), which=lambda c: None, settings_files=[])
        self.assertIn(NAME, [r[1] for r in rows])
        self.assertIn(HOOK, [r[1] for r in rows])


if __name__ == "__main__":
    unittest.main()
