"""builder 任務文字與啟動參數（#303）：commit 改經 commit_tdd.py（訊息檔寫在 <ws>/.box，腳本只認這個位置），
改檔用 CLI 內建的編輯功能，輸出只寫到 <ws>/.box；builder 啟動時 <ws>/.box 也預先授權（訊息檔以 apply_patch 寫入不再逐次核准）。
任務文字給的 commit 指令本身必須被政策放行。全部以假 drive、假 io 測試。"""
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402


class CommitTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.r, _, _ = tlr.make(self.tmp)
        self.t = self.r.build_task()

    def commit_line(self):
        m = re.search(r"python3 -I \S*commit_tdd\.py --worktree \S+ --message-file \S+", self.t)
        self.assertIsNotNone(m, "任務文字缺 commit_tdd.py 指令")
        return m.group(0)

    def test_commit_uses_fixed_script_with_message_file_in_box(self):
        line = self.commit_line()
        self.assertIn(f"--worktree {self.r.wt_path}", line)
        self.assertIn(f"--message-file {os.path.join(self.r.ws, '.box', 'out', self.r.builder_name(), '')}", line)
        self.assertIn("不直接 git commit", self.t)
        self.assertIn("git add", self.t)

    def test_commit_line_from_task_is_allowed_by_policy(self):
        ctx = {"worktree": self.r.wt_path, "box": self.r.box, "ws": self.r.ws}
        cmd = f"git add a.py && {self.commit_line()}"
        self.assertEqual(policy.decide_command(policy.load(), "builder", cmd, ctx, self.r.wt_path), ("allow", ""))

    def test_edit_and_output_rules(self):
        for needle in ("apply_patch", "sed -i", "perl -i", "tee", "/tmp", "2>&1 | tail"):
            self.assertIn(needle, self.t, needle)


class BuilderAddDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def add_dirs(self, argv):
        return [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]

    def test_builder_gets_own_out_dir_under_ws_box(self):
        # #351：commit 訊息檔放 <ws>/.box/out/<builder>/（commit_tdd.py 認 <ws>/.box 底下），<ws>/.box 本身不可寫
        r, drive, _ = tlr.make(self.tmp)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", tlr.ok(tlr.GOOD_BUILD))
        r._builder()
        dirs = self.add_dirs(drive.calls[0])
        self.assertEqual(dirs[0], os.path.join(r.ws, "src", ".git"))
        self.assertIn(os.path.join(r.ws, ".box", "out", r.builder_name()), dirs)
        self.assertNotIn(os.path.join(r.ws, ".box"), dirs)

    def test_reviewer_still_has_no_add_dir(self):
        r, drive, _ = tlr.make(self.tmp)
        drive.on("review", tlr.ok(tlr.finding("spec")))
        r._step(r.reviewer_name("spec"), "claude", "rev", "review", "t", tlr.lead_run.FIND_SCHEMA)
        self.assertEqual(self.add_dirs(drive.calls[0]), [])


if __name__ == "__main__":
    unittest.main()
