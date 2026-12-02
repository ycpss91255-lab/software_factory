import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402
from test_trust_preflight import home_with  # noqa: E402

WS = "/w/proj_ws"
WT = WS + "/.worktree"


def rows_for(home, ws, **kw):
    rows = []
    preflight.check_trust(lambda *r: rows.append(r), ws, ("claude",), home, **kw)
    return rows


class StrictCheckTest(unittest.TestCase):
    def test_parent_record_does_not_count_for_worktree_path(self):
        h = home_with(claude=json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        rows = rows_for(h, WS + "/.worktree/feat-1")
        self.assertFalse(rows[0][0])

    def test_exact_record_passes(self):
        h = home_with(claude=json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        self.assertTrue(rows_for(h, WS)[0][0])

    def test_worktree_root_untrusted_but_auto_on_is_ok(self):
        h = home_with()
        rows = rows_for(h, WT, auto_worktrees=True)
        self.assertTrue(rows[0][0])
        self.assertIn("auto_worktrees", rows[0][2])

    def test_worktree_root_untrusted_and_auto_off_fails_with_fix(self):
        h = home_with()
        rows = rows_for(h, WT, auto_worktrees=False)
        self.assertFalse(rows[0][0])
        self.assertIn("auto_worktrees", rows[0][3])


if __name__ == "__main__":
    unittest.main()
