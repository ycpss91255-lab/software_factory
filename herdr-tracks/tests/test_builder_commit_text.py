import os
import re
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
sys.path.insert(0, HERE)
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402


class CommitTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.r, _, _ = tlr.make(self.tmp)
        with mock.patch.object(tlr.lead_run, "HERE", "/s/herdr-tracks/use"):
            self.t = self.r.build_task()

    def commit_line(self):
        m = re.search(r"python3 -I \S*commit_tdd\.py --worktree \S+ --message-file \S+", self.t)
        self.assertIsNotNone(m, "任務文字缺 commit_tdd.py 指令")
        return m.group(0)

    def test_commit_uses_fixed_script_with_message_file_in_box(self):
        line = self.commit_line()
        self.assertIn(f"--worktree {self.r.wt_path}", line)
        self.assertIn(f"--message-file {os.path.join(self.r.ws, '.box', '')}", line)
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

    def test_builder_gets_ws_box_as_extra_writable_dir(self):
        r, drive, _ = tlr.make(self.tmp)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", tlr.ok(tlr.GOOD_BUILD))
        r._builder()
        dirs = self.add_dirs(drive.calls[0])
        self.assertEqual(dirs[0], os.path.join(r.ws, "src", ".git"))
        self.assertIn(os.path.join(r.ws, ".box"), dirs)

    def test_reviewer_still_has_no_add_dir(self):
        r, drive, _ = tlr.make(self.tmp)
        drive.on("review", tlr.ok(tlr.finding("spec")))
        r._step(r.reviewer_name("spec"), "claude", "rev", "review", "t", tlr.lead_run.FIND_SCHEMA)
        dirs = self.add_dirs(drive.calls[0])
        self.assertEqual(dirs, [os.path.join(r.box, "replay")])
        for builder_dir in (r.box, os.path.join(r.ws, ".box"), os.path.join(r.ws, "src", ".git")):
            self.assertNotIn(builder_dir, dirs)


if __name__ == "__main__":
    unittest.main()
