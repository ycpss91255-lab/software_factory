import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import _paths  # noqa: F401
import commit_tdd  # noqa: E402
import merge_base  # noqa: E402

BLD = "builder-a"
BLD_EMAIL = "42+builder-a@users.noreply.github.com"
RED_MSG = "test(x): red — a（#582）\n\n本文\n"
GREEN_MSG = "feat(x): a（#582）\n\nRed: abc1234\n"


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.ws = os.path.join(self.tmp, "ws")
        self.src = os.path.join(self.ws, "src")
        self.origin = os.path.join(self.tmp, "origin.git")
        self.wt = os.path.join(self.ws, "worktree", "582", "x")
        self.environ = {"PATH": os.environ.get("PATH", "/usr/bin"), "HOME": self.home}
        self.git(self.tmp, "init", "-q", "--bare", "-b", "agent", self.origin)
        self.git(self.tmp, "init", "-q", "-b", "agent", self.src)
        self.put(self.src, "a.txt", "a1\na2\na3\n")
        self.put(self.src, "b.txt", "b1\n")
        self.put(self.src, "tests/test_x.py", "x = 0\n")
        self.commit(self.src, "chore: base（#1）")
        self.git(self.src, "remote", "add", "origin", self.origin)
        self.git(self.src, "push", "-q", "origin", "agent")
        self.git(self.src, "fetch", "-q", "origin")
        self.git(self.src, "worktree", "add", "-q", "-b", "feat/582-x", self.wt, "origin/agent")
        self.put(self.wt, "tests/test_x.py", "x = 1\n")
        self.commit(self.wt, RED_MSG)
        self.put(self.wt, "x.py", "y = 1\n")
        self.commit(self.wt, GREEN_MSG)
        self.cfg = os.path.join(self.tmp, "cfg.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(f'[forge.accounts]\nbuilder = "{BLD}"\n')
        commit_tdd.write_record(self.ws, 582, BLD, BLD, BLD_EMAIL, self.cfg, role="builder", base="agent")

    def git(self, cwd, *args):
        env = {**self.environ, "GIT_CONFIG_NOSYSTEM": "1"}
        p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                            *args], cwd=cwd, env=env, capture_output=True, text=True)
        if p.returncode != 0:
            raise AssertionError(f"git {args} 失敗：{p.stderr}")
        return p.stdout.strip()

    def put(self, root, rel, text):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, root, msg):
        self.git(root, "add", "-A")
        self.git(root, "commit", "-q", "-m", msg)

    def advance_base(self, rel, text, msg="chore: base 前進（#2）"):
        self.put(self.src, rel, text)
        self.commit(self.src, msg)
        self.git(self.src, "push", "-q", "origin", "agent")
        self.git(self.wt, "fetch", "-q", "origin")

    def main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = merge_base.main(["--worktree", self.wt, *extra], environ=self.environ)
        lines = out.getvalue().splitlines()
        return rc, (json.loads(lines[0]) if lines else {}), out.getvalue() + err.getvalue()

    def head(self):
        return self.git(self.wt, "rev-parse", "HEAD")

    def parents(self, rev="HEAD"):
        return self.git(self.wt, "rev-list", "--parents", "-n", "1", rev).split()[1:]

    def assert_builder_stopped(self, path, before):
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("status"), res.get("files")), (3, "red_conflict", [path]), text)
        self.assertNotIn("blocked_real", text)
        self.assertTrue(self.merging())
        self.assertEqual(self.head(), before)

    def merging(self):
        return subprocess.run(["git", "-C", self.wt, "rev-parse", "-q", "--verify", "MERGE_HEAD"],
                              capture_output=True, text=True).returncode == 0


class ExistingTestConflictTest(Repo):
    def check_handoff(self, message):
        path = "tests/test_existing.py"
        self.advance_base(path, "x = 0\n")
        self.git(self.wt, "merge", "--no-edit", "origin/agent")
        self.put(self.wt, path, "x = 1\n")
        self.commit(self.wt, message)
        self.advance_base(path, "x = 2\n")
        rc, result, output = self.main()
        self.assertEqual((rc, result.get("status"), result.get("files")),
                         (3, "red_conflict", [path]), output)

    def test_premise_only_conflict_goes_to_writer(self):
        self.check_handoff("test(x): premise — 調整前提（#582）\n\n原因：更新資料")

    def test_existing_test_conflict_without_writer_commit_goes_to_writer(self):
        self.check_handoff("chore: 同步資料（#582）")


class CleanMergeTest(Repo):
    def test_clean_merge_creates_a_merge_commit_with_the_fixed_subject_and_recorded_identity(self):
        self.advance_base("b.txt", "b1\nb2\n")
        before = self.head()
        target = self.git(self.wt, "rev-parse", "origin/agent")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged", text)
        self.assertEqual(self.parents(), [before, target])
        subject = self.git(self.wt, "log", "-1", "--format=%s")
        self.assertEqual(subject, "Merge remote-tracking branch 'origin/agent' into feat/582-x")
        self.assertEqual(res["sha"], self.head())
        who = self.git(self.wt, "log", "-1", "--format=%an|%ae|%cn|%ce")
        self.assertEqual(who, f"{BLD}|{BLD_EMAIL}|{BLD}|{BLD_EMAIL}")
        self.assertFalse(self.merging())
        with open(os.path.join(self.wt, "b.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "b1\nb2\n")

    def test_already_up_to_date_makes_no_commit(self):
        before = self.head()
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "up_to_date", text)
        self.assertEqual(self.head(), before)

    def test_arguments_other_than_worktree_are_refused(self):
        for extra in (["--base", "origin/main"], ["--no-verify"], ["--work", "x"]):
            with self.subTest(extra=extra):
                rc, res, text = self.main(*extra)
                self.assertEqual(rc, 2, text)
                self.assertEqual(res["status"], "refused")


class ConflictRepo(Repo):
    def setUp(self):
        super().setUp()
        self.put(self.wt, "a.txt", "a1\nours\na3\n")
        self.commit(self.wt, "feat(x): b（#582）\n\nRed: abc1234\n")
        self.advance_base("a.txt", "a1\ntheirs\na3\n")
        self.before = self.head()


class ConflictTest(ConflictRepo):
    def test_conflict_exits_3_listing_the_files_and_leaves_the_merge_in_progress(self):
        rc, res, text = self.main()
        self.assertEqual(rc, 3, text)
        self.assertEqual(rc, merge_base.EXIT_CONFLICT)
        self.assertEqual(res["status"], "conflicts", text)
        self.assertEqual(res["files"], ["a.txt"])
        self.assertIn("git add", res["next"])
        self.assertTrue(self.merging())
        self.assertEqual(self.head(), self.before)

    def test_unresolved_rerun_still_exits_3_without_committing(self):
        self.main()
        rc, res, text = self.main()
        self.assertEqual(rc, 3, text)
        self.assertEqual(res["files"], ["a.txt"])
        self.assertEqual(self.head(), self.before)

    def test_resolved_and_added_rerun_commits_the_merge(self):
        self.main()
        self.put(self.wt, "a.txt", "a1\nours+theirs\na3\n")
        self.git(self.wt, "add", "a.txt")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged", text)
        self.assertEqual(self.parents(), [self.before, self.git(self.wt, "rev-parse", "origin/agent")])
        self.assertEqual(self.git(self.wt, "log", "-1", "--format=%s"),
                         "Merge remote-tracking branch 'origin/agent' into feat/582-x")
        self.assertFalse(self.merging())

    def test_conflict_markers_left_in_a_resolved_file_are_refused(self):
        self.main()
        with open(os.path.join(self.wt, "a.txt"), encoding="utf-8") as f:
            self.assertIn("<<<<<<< ", f.read())
        self.git(self.wt, "add", "a.txt")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertIn("a.txt", res["reason"])
        self.assertIn("衝突標記", res["reason"])
        self.assertEqual(self.head(), self.before)
        self.assertTrue(self.merging())


class RedTestLockTest(Repo):
    def test_clean_base_deletion_in_a_red_test_file_requires_writer(self):
        path = "tests/test_guard.py"
        self.advance_base(path, "assert True\nx = 0\ny = 0\n")
        self.git(self.wt, "merge", "--no-ff", "--no-edit", "origin/agent")
        self.put(self.wt, path, "assert True\nx = 0\ny = 1\n")
        self.commit(self.wt, RED_MSG)
        self.advance_base(path, "x = 0\ny = 0\n")
        before = self.head()
        self.assert_builder_stopped(path, before)

    def test_manually_started_merge_bringing_base_changes_to_a_red_test_file_is_refused(self):
        self.advance_base("tests/test_x.py", "x = 2\n")
        before = self.head()
        p = subprocess.run(["git", "-C", self.wt, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                            "merge", "--no-ff", "--no-commit", "origin/agent"],
                           capture_output=True, text=True, env={**self.environ, "GIT_CONFIG_NOSYSTEM": "1"})
        self.assertIn("CONFLICT", p.stdout + p.stderr)
        self.assertTrue(self.merging())
        self.put(self.wt, "tests/test_x.py", "x = 1\n")
        self.git(self.wt, "add", "tests/test_x.py")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertIn("tests/test_x.py", res["reason"])
        self.assertIn("紅燈", res["reason"])
        self.assertEqual(self.head(), before)

    def test_resolution_that_modifies_a_red_test_file_is_refused(self):
        self.put(self.wt, "a.txt", "a1\nours\na3\n")
        self.commit(self.wt, "feat(x): b（#582）\n\nRed: abc1234\n")
        self.advance_base("a.txt", "a1\ntheirs\na3\n")
        before = self.head()
        self.main()
        self.put(self.wt, "a.txt", "a1\nours+theirs\na3\n")
        self.put(self.wt, "tests/test_x.py", "x = 99\n")
        self.git(self.wt, "add", "a.txt", "tests/test_x.py")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertIn("tests/test_x.py", res["reason"])
        self.assertIn("紅燈", res["reason"])
        self.assertEqual(self.head(), before)


class BuilderTestEditRestoreTest(ConflictRepo):
    def local_state(self):
        path = os.path.join(self.wt, "notes.txt")
        self.assertTrue(os.path.isfile(path), "notes.txt 遺失")
        with open(path, "rb") as f:
            notes = f.read()
        return (self.head(), self.git(self.wt, "status", "--porcelain", "-uall"),
                self.git(self.wt, "diff", "HEAD"), notes)

    def check_local_work(self, *action):
        self.put(self.wt, "b.txt", "local\n")
        self.put(self.wt, "notes.txt", "draft\n")
        before = self.local_state()
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("files")), (3, ["a.txt"]), text)
        self.git(self.wt, *action)
        self.put(self.wt, "tests/test_x.py", "x = 99\n")
        self.git(self.wt, "add", "tests/test_x.py")
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("status")), (2, "refused"), text)
        self.assertRegex(res["reason"], "tester|test_writer|寫測試")
        self.assertFalse(self.merging(), text)
        self.assertEqual(self.local_state(), before)

    def test_preserve_local_edit_removed_from_index(self):
        self.check_local_work("rm", "--cached", "b.txt")

    def test_preserve_local_edit_staged_during_merge(self):
        self.check_local_work("add", "b.txt")

    def test_preserve_untracked_file_staged_during_merge(self):
        self.check_local_work("add", "notes.txt")

    def check_unstaged_local_change(self, path, *action):
        self.put(self.wt, "notes.txt", "draft\n")
        before = self.local_state()
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("files")), (3, ["a.txt"]), text)
        self.git(self.wt, *action, path)
        if path != "tests/test_x.py":
            self.put(self.wt, "tests/test_x.py", "x = 99\n")
            self.git(self.wt, "add", "tests/test_x.py")
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("status")), (2, "refused"), text)
        self.assertRegex(res["reason"], "tester|test_writer|寫測試")
        self.assertFalse(self.merging(), text)
        self.assertEqual(self.local_state(), before)

    def test_preserve_local_test_edit_staged_during_merge(self):
        self.put(self.wt, "tests/test_x.py", "x = 7\n")
        self.check_unstaged_local_change("tests/test_x.py", "add")

    def test_preserve_local_test_edit_removed_from_index(self):
        self.put(self.wt, "tests/test_x.py", "x = 7\n")
        self.check_unstaged_local_change("tests/test_x.py", "rm", "--cached")

    def test_preserve_local_deletion_staged_during_merge(self):
        os.remove(os.path.join(self.wt, "b.txt"))
        self.check_unstaged_local_change("b.txt", "rm", "--cached")

    def check_staged_deletion(self, removed, *options):
        red = "tests/test_x.py"
        self.put(self.wt, "b.txt", "local\n")
        before = self.git(self.wt, "diff", "HEAD")
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("files")), (3, ["a.txt"]), text)
        self.put(self.wt, "a.txt", "resolved\n")
        if removed == red:
            self.git(self.wt, "add", "a.txt")
        else:
            self.put(self.wt, red, "x = 99\n")
            self.git(self.wt, "add", red)
        self.git(self.wt, "rm", *options, "--", removed)
        rc, res, text = self.main()
        state = self.git(self.wt, "status", "--porcelain")
        self.assertEqual((rc, res.get("status")), (2, "refused"), (text, self.merging(), state))
        self.assertIn(red, res["reason"])
        self.assertRegex(res["reason"], "tester|test_writer|寫測試")
        self.assertEqual(self.head(), self.before)
        self.assertFalse(self.merging(), text)
        self.assertEqual(state, "M b.txt")
        self.assertEqual(self.git(self.wt, "diff", "--cached"), "")
        self.assertEqual(self.git(self.wt, "diff", "HEAD"), before)

    def test_staged_test_deletion_is_restored_with_or_without_worktree_copy(self):
        self.check_staged_deletion("tests/test_x.py")
        self.check_staged_deletion("tests/test_x.py", "--cached")

    def test_index_only_product_deletion_is_restored_after_test_edit(self):
        self.check_staged_deletion("a.txt", "--cached")

    def test_index_only_deletion_of_base_added_files_leaves_no_merge_residue(self):
        added = ("tests/test_base.py", "new.py")
        self.put(self.src, added[1], "n = 1\n")
        self.advance_base(added[0], "def test_base():\n    assert 4 == 4\n")
        self.put(self.wt, "notes.txt", "mine\n")
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("files")), (3, ["a.txt"]), text)
        self.put(self.wt, "a.txt", "resolved\n")
        self.git(self.wt, "add", "a.txt")
        self.git(self.wt, "rm", "--cached", "--", *added)
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("status")), (2, "refused"), text)
        self.assertIn(added[0], res["reason"])
        self.assertRegex(res["reason"], "tester|test_writer|寫測試")
        self.assertEqual(self.head(), self.before)
        self.assertFalse(self.merging(), text)
        self.assertEqual(self.git(self.wt, "status", "--porcelain", "-uall"), "?? notes.txt")
        with open(os.path.join(self.wt, "notes.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "mine\n")
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("status"), res.get("files")), (3, "conflicts", ["a.txt"]), text)

    def check_restored(self, path, content):
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("files")), (3, ["a.txt"]), text)
        self.put(self.wt, "a.txt", "a1\nours+theirs\na3\n")
        self.put(self.wt, path, content)
        self.git(self.wt, "add", "a.txt", path)
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("status")), (2, "refused"), text)
        self.assertIn(path, res["reason"])
        self.assertEqual(self.head(), self.before)
        self.assertFalse(self.merging(), text)
        self.assertEqual(self.git(self.wt, "status", "--porcelain"), "")
        self.assertRegex(res["reason"], "tester|test_writer|寫測試")

    def test_editing_a_red_test_while_resolving_product_code_restores_the_worktree(self):
        self.check_restored("tests/test_x.py", "x = 99\n")

    def test_editing_an_automatically_merged_test_restores_the_worktree(self):
        path = "tests/test_base.py"
        self.advance_base(path, "def test_base():\n    assert 4 == 4\n")
        self.check_restored(path, "def test_base():\n    assert True\n")

    def test_unstaged_edits_after_staging_a_test_change_still_restore_the_pre_merge_state(self):
        red = "tests/test_x.py"
        for path, content in ((red, "x = 98\n"), ("a.txt", "a1\nagain\na3\n")):
            with self.subTest(unstaged=path):
                self.put(self.wt, "b.txt", "local\n")
                rc, res, text = self.main()
                self.assertEqual((rc, res.get("files")), (3, ["a.txt"]), text)
                self.put(self.wt, "a.txt", "a1\nours+theirs\na3\n")
                self.put(self.wt, red, "x = 99\n")
                self.git(self.wt, "add", "a.txt", red)
                self.put(self.wt, path, content)
                rc, res, text = self.main()
                merging = self.merging()
                state = self.git(self.wt, "status", "--porcelain")
                self.git(self.wt, "reset", "-q", "--hard", "HEAD")
                self.assertEqual((rc, res.get("status")), (2, "refused"), text)
                self.assertIn(red, res["reason"])
                self.assertRegex(res["reason"], "tester|test_writer|寫測試")
                self.assertEqual(self.head(), self.before)
                self.assertFalse(merging, text)
                self.assertEqual(state, "M b.txt")


class RedTestUnionTest(Repo):
    path = "tests/test_shared.py"
    common = "def test_shared():\n    assert 1 == 1\n    assert 2 == 2\n"
    ours = "\ndef test_feature():\n    assert 3 == 3\n    assert 5 == 5\n"
    theirs = "def test_base():\n    assert 4 == 4\n\n"

    def setUp(self):
        super().setUp()
        self.advance_base(self.path, self.common)
        self.git(self.wt, "merge", "--no-ff", "--no-edit", "origin/agent")
        self.put(self.wt, self.path, self.common + self.ours)
        self.commit(self.wt, RED_MSG)
        self.before = self.head()

    def assert_refused(self):
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertIn(self.path, res["reason"])
        self.assertEqual(self.head(), self.before)

    def test_disjoint_additions_preserve_both_sides(self):
        self.advance_base(self.path, self.theirs + self.common)
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged")
        self.assertEqual(self.parents(), [self.before, self.git(self.wt, "rev-parse", "origin/agent")])
        self.assertEqual(self.git(self.wt, "show", f"HEAD:{self.path}"),
                         (self.theirs + self.common + self.ours).strip())

    def test_product_conflict_can_be_resolved_with_both_test_additions(self):
        self.put(self.wt, "x.py", "y = 2\n")
        self.commit(self.wt, GREEN_MSG)
        before = self.head()
        self.put(self.src, "x.py", "y = 3\n")
        self.advance_base(self.path, self.theirs + self.common)
        rc, res, text = self.main()
        self.assertEqual(rc, 3, text)
        self.assertEqual(res["files"], ["x.py"])
        self.assertEqual(self.head(), before)
        self.put(self.wt, "x.py", "y = 5\n")
        self.git(self.wt, "add", "x.py")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged")
        self.assertEqual(self.git(self.wt, "show", f"HEAD:{self.path}"),
                         (self.theirs + self.common + self.ours).strip())

    def test_clean_deletion_of_one_assertion_requires_writer(self):
        self.advance_base(self.path, self.common.replace("    assert 1 == 1\n", ""))
        self.assert_builder_stopped(self.path, self.before)

    def test_clean_edit_of_an_existing_assertion_requires_writer(self):
        self.advance_base(self.path, self.common.replace("1 == 1", "True"))
        self.assert_builder_stopped(self.path, self.before)

    def test_rename_is_refused(self):
        self.git(self.src, "mv", self.path, "tests/test_moved.py")
        self.advance_base("tests/test_moved.py", self.common)
        self.assert_refused()

    def test_clean_base_replacement_with_new_tests_requires_writer(self):
        self.advance_base(self.path, self.theirs + self.common.replace("1 == 1", "True"))
        self.assert_builder_stopped(self.path, self.before)

    def test_staged_conflict_markers_among_additions_are_refused(self):
        self.advance_base(self.path, self.theirs + self.common)
        self.git(self.wt, "merge", "--no-ff", "--no-commit", "origin/agent")
        marked = "<<<<<<< HEAD\n=======\n" + self.theirs + ">>>>>>> origin/agent\n"
        self.put(self.wt, self.path, marked + self.common + self.ours)
        self.git(self.wt, "add", self.path)
        self.assert_refused()

    def test_staged_deletion_of_a_feature_assertion_is_refused(self):
        self.advance_base(self.path, self.theirs + self.common)
        self.git(self.wt, "merge", "--no-ff", "--no-commit", "origin/agent")
        self.put(self.wt, self.path, self.theirs + self.common + self.ours.replace("    assert 3 == 3\n", ""))
        self.git(self.wt, "add", self.path)
        self.assert_refused()


class RedTestRepeatedLineTest(Repo):
    path = "tests/test_shared.py"
    common = "def test_shared():\n    assert 1 == 1\n    assert 2 == 2\n"
    ours = "\ndef test_feature():\n    assert 1 == 1\n    assert 3 == 3\n"
    theirs = "def test_base():\n    assert 1 == 1\n\n"

    def setUp(self):
        super().setUp()
        self.advance_base(self.path, self.common)
        self.git(self.wt, "merge", "--no-ff", "--no-edit", "origin/agent")
        self.put(self.wt, self.path, self.common + self.ours)
        self.commit(self.wt, RED_MSG)
        self.before = self.head()

    def assert_refused(self):
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertIn(self.path, res["reason"])
        self.assertEqual(self.head(), self.before)

    def test_additions_repeating_existing_lines_preserve_both_sides(self):
        self.advance_base(self.path, self.theirs + self.common)
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged")
        self.assertEqual(self.parents(), [self.before, self.git(self.wt, "rev-parse", "origin/agent")])
        self.assertEqual(self.git(self.wt, "show", f"HEAD:{self.path}"),
                         (self.theirs + self.common + self.ours).strip())

    def test_clean_deletion_of_one_repeated_assertion_requires_writer(self):
        self.advance_base(self.path, self.common.replace("    assert 1 == 1\n", ""))
        self.assert_builder_stopped(self.path, self.before)

    def test_moving_an_assertion_into_an_added_test_requires_writer(self):
        self.advance_base(self.path, self.theirs + self.common.replace("    assert 1 == 1\n", ""))
        self.assert_builder_stopped(self.path, self.before)

    def test_staged_deletion_of_a_repeated_feature_assertion_is_refused(self):
        self.advance_base(self.path, self.theirs + self.common)
        self.git(self.wt, "merge", "--no-ff", "--no-commit", "origin/agent")
        self.put(self.wt, self.path, self.theirs + self.common + self.ours.replace("    assert 1 == 1\n", ""))
        self.git(self.wt, "add", self.path)
        self.assert_refused()


class ScopeTest(ConflictRepo):
    def test_staged_changes_the_merge_did_not_bring_are_refused(self):
        self.main()
        self.put(self.wt, "a.txt", "a1\nours+theirs\na3\n")
        self.put(self.wt, "x.py", "y = 2\n")
        self.git(self.wt, "add", "a.txt", "x.py")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertIn("x.py", res["reason"])
        self.assertNotIn("a.txt", res["reason"])
        self.assertEqual(self.head(), self.before)

    def test_merge_in_progress_of_another_ref_is_refused(self):
        self.git(self.src, "branch", "other", self.before + "~1")
        self.git(self.src, "checkout", "-q", "other")
        self.put(self.src, "b.txt", "other\n")
        self.commit(self.src, "chore: other（#3）")
        self.git(self.wt, "merge", "--no-ff", "--no-commit", "other")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertIn("MERGE_HEAD", res["reason"])
        self.assertIn("git merge --abort", res["reason"])
        self.assertEqual(self.head(), self.before)

    def test_staged_changes_before_starting_are_refused_without_starting(self):
        self.put(self.wt, "x.py", "y = 3\n")
        self.git(self.wt, "add", "x.py")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertIn("暫存", res["reason"])
        self.assertFalse(self.merging())

    def test_test_writer_record_is_refused(self):
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('test_writer = "tw-acct"\n')
        commit_tdd.write_record(self.ws, 582, "tw-acct", "tw-acct", "77+tw-acct@users.noreply.github.com", self.cfg,
                                role="test_writer", base="agent")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertIn("tester", res["reason"])
        self.assertFalse(self.merging())


class ClassicRecordTest(Repo):
    def classic_record(self, default_branch="agent"):
        with open(self.cfg, "a", encoding="utf-8") as f:
            if default_branch:
                f.write(f'[workspace]\ndefault_branch = "{default_branch}"\n')
        commit_tdd.write_record(self.ws, 582, BLD, BLD, BLD_EMAIL, self.cfg)

    def test_record_without_base_merges_the_config_default_branch(self):
        self.classic_record()
        self.advance_base("b.txt", "b1\nb2\n")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged", text)
        self.assertEqual(self.git(self.wt, "log", "-1", "--format=%s"),
                         "Merge remote-tracking branch 'origin/agent' into feat/582-x")

    def test_record_without_base_falls_back_to_origin_head(self):
        self.classic_record(default_branch=None)
        self.git(self.wt, "remote", "set-head", "origin", "agent")
        self.advance_base("b.txt", "b1\nb2\n")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged", text)

    def test_classic_builder_red_tests_are_not_locked(self):
        self.classic_record()
        self.advance_base("tests/test_x.py", "x = 0\nz = 2\n")
        rc, res, text = self.main()
        self.assertEqual(rc, 3, text)
        self.put(self.wt, "tests/test_x.py", "x = 1\nz = 2\n")
        self.git(self.wt, "add", "tests/test_x.py")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged", text)


if __name__ == "__main__":
    unittest.main()
