"""lead 的 worktree 路徑（#238）：<ws>/worktree/<issue>/<slug>；過渡期舊位置已存在就沿用，新建一律用新位置。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import lead_run  # noqa: E402
from test_lead_run import make  # noqa: E402


class LeadWorktreePathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_new_layout_path(self):
        r, _, _ = make(self.tmp)
        self.assertEqual(r.wt_path, os.path.join(self.tmp, "p_ws", "worktree", "7", "demo"))

    def test_branch_type_does_not_change_the_folder(self):
        r, _, _ = make(self.tmp, branch_type="fix")
        self.assertEqual(r.wt_path, os.path.join(self.tmp, "p_ws", "worktree", "7", "demo"))
        self.assertEqual(r.branch, "fix/7-demo")

    def test_existing_legacy_worktree_is_reused(self):
        legacy = os.path.join(self.tmp, "p_ws", ".worktree", "feat-7-demo")
        os.makedirs(legacy)
        r, _, cmds = make(self.tmp)
        self.assertEqual(r.wt_path, legacy)
        r.ensure_worktree()
        self.assertFalse([c for c in cmds if any("worktree-add.sh" in x for x in c)], "已存在就不再建立")

    def test_new_worktree_is_created_with_the_add_script(self):
        r, _, cmds = make(self.tmp)
        r.ensure_worktree()
        add = [c for c in cmds if any("worktree-add.sh" in x for x in c)][0]
        self.assertEqual(add[-2:], [os.path.join(self.tmp, "p_ws"), "feat/7-demo"])

    def test_dry_run_plan_reports_the_new_path(self):
        r, _, _ = make(self.tmp)
        self.assertEqual(lead_run.plan(r, "acct")["worktree"], os.path.join(self.tmp, "p_ws", "worktree", "7", "demo"))

    def test_cli_has_no_wt_dir_option(self):
        with self.assertRaises(SystemExit):
            lead_run.main(["--config", "c", "--issue", "7", "--slug", "demo", "--ws", "w", "--cwd", "c", "--wt-dir", ".wt"])


if __name__ == "__main__":
    unittest.main()
