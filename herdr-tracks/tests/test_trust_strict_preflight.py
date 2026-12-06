import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import preflight  # noqa: E402
from test_trust_preflight import home_with  # noqa: E402

WS = "/w/proj_ws"
WT = WS + "/worktree"


def rows_for(home, ws, kinds=("claude",), **kw):
    rows = []
    preflight.check_trust(lambda *r: rows.append(r), ws, kinds, home, **kw)
    return rows


class StrictCheckTest(unittest.TestCase):
    def test_parent_record_does_not_count_for_worktree_path(self):
        h = home_with(claude=json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        rows = rows_for(h, WS + "/worktree/1/feat")
        self.assertFalse(rows[0][0])

    def test_exact_record_passes(self):
        h = home_with(claude=json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        self.assertTrue(rows_for(h, WS)[0][0])

    # worktree 根目錄的 auto_worktrees 列只對 agy（逐一寫入 worktree）；claude、codex 由 src 涵蓋（#389）
    def test_worktree_root_untrusted_but_auto_on_is_ok(self):
        h = home_with()
        rows = rows_for(h, WT, kinds=("agy",), auto_worktrees=True)
        self.assertTrue(rows[0][0])
        self.assertIn("auto_worktrees", rows[0][2])

    def test_worktree_root_untrusted_and_auto_off_fails_with_fix(self):
        h = home_with()
        rows = rows_for(h, WT, kinds=("agy",), auto_worktrees=False)
        self.assertFalse(rows[0][0])
        self.assertIn("auto_worktrees", rows[0][3])

    def test_worktree_root_is_covered_by_src_for_repo_scoped_kinds(self):
        h = home_with()
        rows = rows_for(h, WT, kinds=("claude", "codex"), auto_worktrees=False)
        self.assertEqual([r[0] for r in rows], [True, True])
        self.assertIn("src", rows[0][2])


if __name__ == "__main__":
    unittest.main()
