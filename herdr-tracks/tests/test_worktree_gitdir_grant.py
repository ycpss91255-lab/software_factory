import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
sys.path.insert(0, HERE)
import test_lead_run as tlr  # noqa: E402


def add_dirs(argv):
    return [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]


class WorktreeGitdirGrantTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.r, self.drive, _ = tlr.make(self.tmp)
        os.makedirs(self.r.wt_path, exist_ok=True)
        self.common = os.path.join(self.r.ws, "src", ".git")

    def point(self, target):
        os.makedirs(target if os.path.isabs(target) else os.path.join(self.r.wt_path, target), exist_ok=True)
        with open(os.path.join(self.r.wt_path, ".git"), "w", encoding="utf-8") as f:
            f.write(f"gitdir: {target}\n")

    def writer_dirs(self):
        self.drive.on("test-writer", tlr.ok({"status": "done"}))
        self.r._step("i7-codex-test-writer", "codex", "tw", "test_writer", "t", {})
        return add_dirs(self.drive.calls[-1])

    def builder_dirs(self):
        self.drive.on("builder", tlr.ok(tlr.GOOD_BUILD))
        self.r._builder()
        return add_dirs(self.drive.calls[-1])

    def test_test_writer_gets_worktree_gitdir(self):
        gitdir = os.path.join(self.common, "worktrees", "demo")
        self.point(gitdir)
        dirs = self.writer_dirs()
        self.assertEqual(dirs[0], self.common)
        self.assertIn(os.path.realpath(gitdir), dirs)

    def test_builder_gets_worktree_gitdir(self):
        gitdir = os.path.join(self.common, "worktrees", "demo")
        self.point(gitdir)
        dirs = self.builder_dirs()
        self.assertEqual(dirs[0], self.common)
        self.assertIn(os.path.realpath(gitdir), dirs)
        self.assertEqual(len(dirs), len(set(dirs)))

    def test_gitdir_taken_from_pointer_not_directory_name(self):
        gitdir = os.path.join(self.common, "worktrees", os.path.basename(self.r.wt_path) + "1")
        self.point(gitdir)
        dirs = self.writer_dirs()
        self.assertIn(os.path.realpath(gitdir), dirs)
        self.assertNotIn(os.path.join(self.common, "worktrees", os.path.basename(self.r.wt_path)), dirs)

    def test_relative_pointer_resolved_from_worktree(self):
        gitdir = os.path.join(self.common, "worktrees", "rel")
        self.point(os.path.relpath(gitdir, self.r.wt_path))
        self.assertIn(os.path.realpath(gitdir), self.writer_dirs())

    def test_no_pointer_adds_nothing_extra(self):
        self.assertEqual(self.writer_dirs()[:1], [self.common])
        self.assertFalse(any(os.sep + "worktrees" in d for d in self.writer_dirs()))

    def test_pointer_outside_common_worktrees_not_granted(self):
        for target in (os.path.join(self.tmp, "elsewhere"), self.common,
                       os.path.join(self.common, "worktrees"),
                       os.path.join(self.common, "worktrees", "demo", "sub")):
            self.point(target)
            dirs = self.writer_dirs()
            self.assertNotIn(os.path.realpath(target), [os.path.realpath(d) for d in dirs[1:]], target)

    def test_non_pointer_git_file_adds_nothing(self):
        with open(os.path.join(self.r.wt_path, ".git"), "w", encoding="utf-8") as f:
            f.write("not a pointer\n")
        self.assertFalse(any(os.sep + "worktrees" in d for d in self.writer_dirs()))

    def test_reviewer_still_has_no_add_dir(self):
        self.point(os.path.join(self.common, "worktrees", "demo"))
        self.drive.on("review", tlr.ok(tlr.finding("spec")))
        self.r._step(self.r.reviewer_name("spec"), "claude", "rev", "review", "t", tlr.lead_run.FIND_SCHEMA)
        self.assertEqual(add_dirs(self.drive.calls[-1]), [])


if __name__ == "__main__":
    unittest.main()
