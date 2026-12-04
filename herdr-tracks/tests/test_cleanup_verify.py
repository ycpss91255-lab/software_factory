"""#197：刪除後必須驗證路徑已消失，不可只看結束碼（Windows 資料夾被 pane 占用時 rmdir 回 0 卻沒刪掉）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import cleanup  # noqa: E402
from test_cleanup import mkplan  # noqa: E402

RW = "work\\proj_ws\\.worktree\\feat-7-demo"


def plan_remote():
    return mkplan(machine="win", ssh_target="u@h", remote_worktree=RW)


class FakeRun:
    """rmdir 的結束碼永遠 0；驗證指令（if exist）依 gone 序列回報路徑是否已消失。"""

    def __init__(self, gone):
        self.gone = list(gone)
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        line = cmd[-1] if isinstance(cmd, list) else str(cmd)
        if "if exist" in line:
            gone = self.gone.pop(0) if self.gone else True
            return (0, "") if gone else (1, "仍存在")
        return 0, "檔案正由另一個程序使用" if "rmdir" in line else ""


def remote_results(res):
    return [r for r in res["results"] if r["kind"] == "remote_worktree"]


class PlanTest(unittest.TestCase):
    def test_remote_worktree_item_has_verify_command(self):
        it = [i for i in plan_remote()["items"] if i["kind"] == "remote_worktree"][0]
        self.assertIn("verify", it)
        self.assertIn("if exist", it["verify"][-1])
        self.assertIn(RW, it["verify"][-1])


class VerifyTest(unittest.TestCase):
    def test_exit0_but_path_still_exists_is_failed(self):
        run = FakeRun(gone=[False, False])
        res = cleanup.execute(plan_remote(), run, dry_run=False)
        r = remote_results(res)[0]
        self.assertEqual(r["status"], "failed")
        self.assertIn("仍存在", r["output"])
        self.assertIn("占用", r["output"])

    def test_retry_once_then_success(self):
        run = FakeRun(gone=[False, True])
        res = cleanup.execute(plan_remote(), run, dry_run=False)
        self.assertEqual(remote_results(res)[0]["status"], "done")
        self.assertEqual(sum(1 for c in run.calls if "rmdir" in c[-1]), 2)

    def test_gone_on_first_check_no_retry(self):
        run = FakeRun(gone=[True])
        res = cleanup.execute(plan_remote(), run, dry_run=False)
        self.assertEqual(remote_results(res)[0]["status"], "done")
        self.assertEqual(sum(1 for c in run.calls if "rmdir" in c[-1]), 1)

    def test_dry_run_does_not_verify_or_delete(self):
        run = FakeRun(gone=[])
        res = cleanup.execute(plan_remote(), run, dry_run=True)
        self.assertEqual(remote_results(res)[0]["status"], "dry-run")
        self.assertFalse([c for c in run.calls if "rmdir" in c[-1] or "if exist" in c[-1]])

    def test_failed_item_does_not_stop_others(self):
        run = FakeRun(gone=[False, False])
        res = cleanup.execute(plan_remote(), run, dry_run=False)
        self.assertEqual(len(res["results"]), len(plan_remote()["items"]))


class LocalWorktreeTest(unittest.TestCase):
    def _plan(self):
        return mkplan()

    def test_prune_says_deleted_but_path_exists_is_failed(self):
        def run(cmd):
            if cmd[0] == "bash":
                return 0, "已刪除：/w/proj_ws/.worktree/feat-7-demo\n"
            return 0, ""
        res = cleanup.execute(self._plan(), run, dry_run=False, exists=lambda p: True)
        wt = [r for r in res["results"] if r["kind"] == "worktree"][0]
        self.assertEqual(wt["status"], "failed")
        self.assertIn("仍存在", wt["output"])

    def test_prune_deleted_and_path_gone_is_done(self):
        def run(cmd):
            if cmd[0] == "bash":
                return 0, "已刪除：/w/proj_ws/.worktree/feat-7-demo\n"
            return 0, ""
        res = cleanup.execute(self._plan(), run, dry_run=False, exists=lambda p: False)
        self.assertEqual([r for r in res["results"] if r["kind"] == "worktree"][0]["status"], "done")

    def test_removed_empty_issue_dir_must_really_be_gone(self):
        def run(cmd):
            if cmd[0] == "bash":
                return 0, "已刪除：/w/proj_ws/worktree/7/demo\n已移除空資料夾：/w/proj_ws/worktree/7\n"
            return 0, ""
        res = cleanup.execute(self._plan(), run, dry_run=False, exists=lambda p: p == "/w/proj_ws/worktree/7")
        wt = [r for r in res["results"] if r["kind"] == "worktree"][0]
        self.assertEqual(wt["status"], "failed")
        self.assertIn("/w/proj_ws/worktree/7", wt["output"])
        res = cleanup.execute(self._plan(), run, dry_run=False, exists=lambda p: False)
        self.assertEqual([r for r in res["results"] if r["kind"] == "worktree"][0]["status"], "done")

    def test_detached_tree_line_is_verified_by_its_path_only(self):
        seen = []

        def run(cmd):
            if cmd[0] == "bash":
                return 0, "已刪除：/w/proj_ws/worktree/7/verify（分離 HEAD）\n已刪除：/w/proj_ws/.worktree/feat-7-demo（分支 feat/7-demo，舊結構）\n"
            return 0, ""
        res = cleanup.execute(self._plan(), run, dry_run=False, exists=lambda p: seen.append(p) or False)
        self.assertEqual([r for r in res["results"] if r["kind"] == "worktree"][0]["status"], "done")
        self.assertEqual(seen, ["/w/proj_ws/worktree/7/verify", "/w/proj_ws/.worktree/feat-7-demo"])

    def test_prune_kept_dirty_worktree_not_marked_failed(self):
        def run(cmd):
            if cmd[0] == "bash":
                return 0, "警告：保留 /w/proj_ws/.worktree/feat-7-demo（有未提交變更）\n"
            return 0, ""
        res = cleanup.execute(self._plan(), run, dry_run=False, exists=lambda p: True)
        self.assertEqual([r for r in res["results"] if r["kind"] == "worktree"][0]["status"], "done")


class CommentTest(unittest.TestCase):
    def test_comment_lists_undeleted_path_and_reason(self):
        run = FakeRun(gone=[False, False])
        res = cleanup.execute(plan_remote(), run, dry_run=False)
        body = cleanup.render_comment(7, 9, "abc1234", res, "work/proj_ws")
        self.assertIn("未清理的項目與原因", body)
        self.assertIn("仍存在", body)


if __name__ == "__main__":
    unittest.main()
