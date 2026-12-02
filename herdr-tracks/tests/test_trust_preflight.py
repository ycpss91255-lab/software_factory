import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402
import test_preflight as tp  # noqa: E402

WS = "/w/proj_ws"


def home_with(claude=None, codex=None, agy=None):
    h = tempfile.mkdtemp()
    for rel, text in ((".claude.json", claude), (".codex/config.toml", codex),
                      (".gemini/antigravity-cli/settings.json", agy)):
        if text is not None:
            p = os.path.join(h, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
    return h


def rows_for(home, kinds=("claude", "codex", "agy"), ws=WS):
    rows = []
    preflight.check_trust(lambda *r: rows.append(r), ws, kinds, home)
    return rows


class TrustCheckTest(unittest.TestCase):
    def test_all_trusted_pass(self):
        h = home_with(claude=json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}),
                      codex=f'[projects."{WS}"]\ntrust_level = "trusted"\n',
                      agy=json.dumps({"trustedWorkspaces": [WS]}))
        rows = rows_for(h)
        self.assertEqual([r[0] for r in rows], [True, True, True])
        self.assertEqual([r[1] for r in rows], ["資料夾信任：agy", "資料夾信任：claude", "資料夾信任：codex"])   # 依名稱排序

    def test_untrusted_fails_with_init_fix(self):
        rows = rows_for(home_with())
        self.assertEqual([r[0] for r in rows], [False, False, False])
        self.assertIn("trust.py", rows[0][3])
        self.assertIn("--apply", rows[0][3])
        self.assertIn(WS, rows[0][3])

    def test_only_listed_kinds_are_checked(self):
        rows = rows_for(home_with(), kinds=("codex",))
        self.assertEqual(len(rows), 1)
        self.assertIn("codex", rows[0][1])

    def test_unparseable_is_undeterminable_not_failure(self):
        rows = rows_for(home_with(claude="{bad"), kinds=("claude",))
        self.assertTrue(rows[0][0])
        self.assertIn("無法判定", rows[0][2])

    def test_check_is_read_only(self):
        h = home_with()
        rows_for(h)
        self.assertEqual(os.listdir(h), [])


class CollectWiringTest(unittest.TestCase):
    def test_collect_checks_trust_only_when_ws_dir_is_set(self):
        cfg = {"roles": {"coding": "codex"}}
        rows = preflight.collect(cfg, run=tp.fake_run(), which=lambda c: "/bin/" + c)
        self.assertFalse([r for r in rows if "資料夾信任" in r[1]])


if __name__ == "__main__":
    unittest.main()
