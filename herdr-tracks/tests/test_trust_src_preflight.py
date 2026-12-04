"""預檢：src 與工作區根需由 init 信任（#180）。唯讀，臨時 HOME。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402
import test_preflight as tp  # noqa: E402
from test_trust_preflight import home_with  # noqa: E402

WS = "/w/proj_ws"


def trust_rows(home, cfg_extra=None):
    cfg = {"roles": {"coding": "claude"}, "workspace": {"ws_dir": WS}}
    cfg.update(cfg_extra or {})
    old = os.environ.get("HOME")
    os.environ["HOME"] = home
    try:
        rows = preflight.collect(cfg, run=tp.fake_run(), which=lambda c: "/bin/" + c)
    finally:
        if old is None:
            del os.environ["HOME"]
        else:
            os.environ["HOME"] = old
    return [r for r in rows if "資料夾信任" in r[1]]


class SrcTrustCheckTest(unittest.TestCase):
    def test_src_row_present_and_fails_when_untrusted(self):
        h = home_with(claude=json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        rows = [r for r in trust_rows(h) if "src" in r[1]]
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0][0])
        self.assertIn("--role init", rows[0][3])
        self.assertIn(WS + "/src", rows[0][3])

    def test_src_passes_when_exactly_trusted(self):
        h = home_with(claude=json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True},
                                                      WS + "/src": {"hasTrustDialogAccepted": True}}}))
        rows = [r for r in trust_rows(h) if "src" in r[1]]
        self.assertTrue(rows[0][0])

    def test_collect_checks_trust_of_the_new_worktree_root(self):
        h = home_with()
        rows = [r for r in trust_rows(h) if "worktree" in r[1]]
        self.assertTrue(rows)
        self.assertTrue(all(WS + "/worktree" in r[2] for r in rows), rows)
        self.assertFalse(any(".worktree" in r[2] for r in rows), rows)

    def test_workspace_root_fix_uses_init_role(self):
        h = home_with()
        rows = [r for r in trust_rows(h) if "src" not in r[1] and "worktree" not in r[1]]
        self.assertFalse(rows[0][0])
        self.assertIn("--role init", rows[0][3])

    def test_unparsable_settings_do_not_fail_src_row(self):
        h = home_with(claude="{bad")
        rows = [r for r in trust_rows(h) if "src" in r[1]]
        self.assertTrue(rows[0][0])
        self.assertIn("無法判定", rows[0][2])


if __name__ == "__main__":
    unittest.main()
