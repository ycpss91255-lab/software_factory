import os
import stat
import unittest

from helpers import WsCase, git


class WorktreeAddTest(WsCase):
    def wt(self, *parts):
        return os.path.join(self.ws, "worktree", *parts)

    def test_branch_maps_to_issue_and_slug(self):
        p = self.script("worktree-add.sh", self.ws, "fix/1073-review")
        self.assertEqual(p.returncode, 0, p.stderr)
        path = self.wt("1073", "review")
        self.assertEqual(p.stdout.strip(), path)
        self.assertTrue(os.path.isdir(path))
        self.assertEqual(git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "fix/1073-review")
        self.assertIn(os.path.realpath(path), [os.path.realpath(w) for w in self.worktrees()])

    def test_feat_branch(self):
        p = self.script("worktree-add.sh", self.ws, "feat/89-workflow")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(self.wt("89", "workflow")))

    def test_description_with_slash_becomes_dash(self):
        p = self.script("worktree-add.sh", self.ws, "feat/5-part/one")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(self.wt("5", "part-one")))

    def test_branch_without_description_uses_type_as_slug(self):
        p = self.script("worktree-add.sh", self.ws, "fix/42")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(self.wt("42", "fix")))

    def test_second_level_is_always_present(self):
        self.assertEqual(self.script("worktree-add.sh", self.ws, "feat/7-only").returncode, 0)
        self.assertFalse(os.path.isdir(os.path.join(self.wt("7"), ".git")))
        self.assertTrue(os.path.exists(os.path.join(self.wt("7", "only"), ".git")))

    def test_several_trees_of_one_issue_share_the_issue_folder(self):
        self.assertEqual(self.script("worktree-add.sh", self.ws, "feat/7-impl").returncode, 0)
        self.assertEqual(self.script("worktree-add.sh", self.ws, "test/7-verify").returncode, 0)
        self.assertEqual(sorted(os.listdir(self.wt("7"))), ["impl", "verify"])

    def test_unnumbered_branch_is_rejected_with_example(self):
        p = self.script("worktree-add.sh", self.ws, "fix-42")
        self.assertEqual(p.returncode, 1)
        self.assertIn("--issue", p.stderr)
        self.assertIn("worktree/<issue>/<slug>", p.stderr)
        self.assertEqual(os.listdir(os.path.join(self.ws, "worktree")), [])
        self.assertEqual(len(self.worktrees()), 1)

    def test_explicit_issue_and_slug_for_purpose_names(self):
        p = self.script("worktree-add.sh", self.ws, "feat/foo", "--issue", "adr-0010", "--slug", "draft")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), self.wt("adr-0010", "draft"))

    def test_explicit_issue_only_derives_slug_from_branch(self):
        p = self.script("worktree-add.sh", self.ws, "feat/foo-bar", "--issue", "9")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(self.wt("9", "foo-bar")))

    def test_invalid_explicit_values_are_refused_without_creating_anything(self):
        for args in (["--issue", "../x", "--slug", "a"], ["--issue", "1/2", "--slug", "a"], ["--issue", "5", "--slug", "a/b"],
                     ["--issue", "5", "--slug", ".."], ["--issue", "5", "--slug", ""], ["--issue", "", "--slug", "a"]):
            p = self.script("worktree-add.sh", self.ws, "feat/5-x", *args)
            self.assertEqual(p.returncode, 4, (args, p.stderr))
            self.assertIn("worktree/<issue>/<slug>", p.stderr)
        self.assertEqual(os.listdir(os.path.join(self.ws, "worktree")), [])
        self.assertEqual(len(self.worktrees()), 1)

    def test_based_on_latest_main(self):
        self.commit(self.src, "SECOND", "second")
        git(self.src, "push", "-q", "origin", "main")
        p = self.script("worktree-add.sh", self.ws, "fix/1-a")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(git(self.wt("1", "a"), "rev-parse", "HEAD").stdout, git(self.src, "rev-parse", "main").stdout)

    def test_slug_conflict_exits_nonzero(self):
        self.assertEqual(self.script("worktree-add.sh", self.ws, "feat/3-foo").returncode, 0)
        p = self.script("worktree-add.sh", self.ws, "fix/3-foo")
        self.assertEqual(p.returncode, 2)
        self.assertIn("衝突", p.stderr)
        self.assertEqual(len(self.worktrees()), 2)

    def test_existing_legacy_tree_of_same_branch_conflicts(self):
        self.make_tree("feat/3-old", legacy=True)
        p = self.script("worktree-add.sh", self.ws, "feat/3-old")
        self.assertEqual(p.returncode, 2)
        self.assertIn(".worktree", p.stderr)
        self.assertFalse(os.path.exists(self.wt("3")))

    def test_new_trees_never_use_legacy_location(self):
        self.assertEqual(self.script("worktree-add.sh", self.ws, "feat/3-new").returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".worktree")))

    def test_local_main_behind_remote_leaves_src_untouched(self):
        local = git(self.src, "rev-parse", "main").stdout.strip()
        head = git(self.src, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        self.advance_remote()
        p = self.script("worktree-add.sh", self.ws, "fix/2-a")
        self.assertIn("落後", p.stderr)
        self.assertEqual(git(self.src, "rev-parse", "main").stdout.strip(), local)
        self.assertEqual(git(self.src, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), head)
        self.assertEqual(git(self.src, "status", "--porcelain").stdout, "")

    def test_local_base_behind_remote_builds_from_origin_tip(self):
        local = git(self.src, "rev-parse", "main").stdout.strip()
        self.advance_remote()
        p = self.script("worktree-add.sh", self.ws, "fix/2-a")
        self.assertEqual(p.returncode, 0, p.stderr)
        path = self.wt("2", "a")
        self.assertEqual(p.stdout.strip(), path)
        tip = git(self.src, "rev-parse", "origin/main").stdout.strip()
        self.assertNotEqual(tip, local)
        self.assertEqual(git(path, "rev-parse", "HEAD").stdout.strip(), tip)
        self.assertIn("落後", p.stderr)
        self.assertIn("origin/main", p.stderr)
        self.assertNotEqual(git(path, "rev-parse", "--abbrev-ref", "fix/2-a@{upstream}", check=False).returncode, 0)
        self.assertEqual(git(self.src, "rev-parse", "main").stdout.strip(), local)

    def test_dir_name_override_is_refused(self):
        p = self.script("worktree-add.sh", self.ws, "fix/9-a", env={"WT_DIR_NAME": "wt"})
        self.assertEqual(p.returncode, 4)
        self.assertIn("worktree/<issue>/<slug>", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.ws, "wt")))
        self.assertEqual(self.script("worktree-add.sh", self.ws, "fix/9-a", env={"WT_DIR_NAME": "worktree"}).returncode, 0)

    def test_coexists_with_box(self):
        os.makedirs(os.path.join(self.ws, ".box"))
        self.assertEqual(self.script("worktree-add.sh", self.ws, "feat/6-x").returncode, 0)
        self.assertTrue(os.path.isdir(os.path.join(self.ws, ".box")))

    def test_missing_args(self):
        self.assertEqual(self.script("worktree-add.sh").returncode, 1)

    def test_ws_without_src(self):
        os.makedirs(os.path.join(self.root, "empty_ws"))
        p = self.script("worktree-add.sh", os.path.join(self.root, "empty_ws"), "x/1-a")
        self.assertEqual(p.returncode, 1)


class WorktreeAddCheckPathTest(WsCase):
    def check(self, path):
        return self.script("worktree-add.sh", self.ws, "--check-path", path)

    def test_conforming_paths_pass(self):
        for rel in ("worktree/238/layout", "worktree/adr-0010/draft", "worktree/1073/review"):
            self.assertEqual(self.check(os.path.join(self.ws, rel)).returncode, 0, rel)

    def test_non_conforming_paths_are_refused_with_reason_and_example(self):
        bad = [".worktree/feat-238-x",
               "worktree/238",
               "worktree/238/a/b",
               "worktree/238/../x",
               "worktree//238/a",
               "elsewhere/238/a",
               "src/worktree/238/a",
               "worktree/ a/b"]
        for rel in bad:
            p = self.check(os.path.join(self.ws, rel))
            self.assertEqual(p.returncode, 4, rel)
            self.assertIn("worktree/<issue>/<slug>", p.stderr, rel)
            self.assertIn("worktree/1073/review", p.stderr, rel)

    def test_relative_and_foreign_ws_paths_are_refused(self):
        self.assertEqual(self.check("worktree/238/a").returncode, 4)
        self.assertEqual(self.check(os.path.join(self.root, "other_ws", "worktree", "238", "a")).returncode, 4)

    def test_check_path_creates_nothing(self):
        self.check(os.path.join(self.ws, "worktree", "238", "a"))
        self.assertEqual(os.listdir(os.path.join(self.ws, "worktree")), [])


class WorktreeAddPrTest(WsCase):
    def _fake_gh(self, branch="feat/238-from-pr"):
        d = os.path.join(self.root, "bin")
        os.makedirs(d)
        gh = os.path.join(d, "gh")
        with open(gh, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\n'
                    'case "$1 $2" in\n'
                    f'  "pr view") echo "{branch}";;\n'
                    f'  "pr checkout") git checkout -q -b {branch};;\n'
                    'esac\n')
        os.chmod(gh, os.stat(gh).st_mode | stat.S_IEXEC)
        return d

    def test_pr_checkout_uses_branch_for_issue_and_slug(self):
        env = {"PATH": self._fake_gh() + os.pathsep + os.environ["PATH"], "GH_TOKEN": "dummy"}
        p = self.script("worktree-add.sh", self.ws, "--pr", "7", env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        path = os.path.join(self.ws, "worktree", "238", "from-pr")
        self.assertTrue(os.path.isdir(path))
        self.assertEqual(git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "feat/238-from-pr")

    def test_pr_with_unnumbered_branch_needs_explicit_issue(self):
        env = {"PATH": self._fake_gh("feat/from-pr") + os.pathsep + os.environ["PATH"], "GH_TOKEN": "dummy"}
        p = self.script("worktree-add.sh", self.ws, "--pr", "7", env=env)
        self.assertEqual(p.returncode, 1)
        self.assertIn("--issue", p.stderr)
        self.assertEqual(os.listdir(os.path.join(self.ws, "worktree")), [])
        p = self.script("worktree-add.sh", self.ws, "--pr", "7", "--issue", "7", env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.ws, "worktree", "7", "from-pr")))

    def test_failed_pr_checkout_leaves_no_empty_issue_folder(self):
        d = self._fake_gh()
        gh = os.path.join(d, "gh")
        with open(gh, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\ncase "$1 $2" in\n  "pr view") echo "feat/238-from-pr";;\n  "pr checkout") exit 1;;\nesac\n')
        env = {"PATH": d + os.pathsep + os.environ["PATH"], "GH_TOKEN": "dummy"}
        p = self.script("worktree-add.sh", self.ws, "--pr", "7", env=env)
        self.assertEqual(p.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree", "238")), "失敗後不留空的 issue 資料夾")
        self.assertEqual(len(self.worktrees()), 1)

    def test_failed_pr_checkout_keeps_an_issue_folder_that_has_other_trees(self):
        self.assertEqual(self.script("worktree-add.sh", self.ws, "feat/238-first").returncode, 0)
        d = self._fake_gh()
        with open(os.path.join(d, "gh"), "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\ncase "$1 $2" in\n  "pr view") echo "feat/238-from-pr";;\n  "pr checkout") exit 1;;\nesac\n')
        env = {"PATH": d + os.pathsep + os.environ["PATH"], "GH_TOKEN": "dummy"}
        self.assertEqual(self.script("worktree-add.sh", self.ws, "--pr", "7", env=env).returncode, 1)
        self.assertTrue(os.path.isdir(os.path.join(self.ws, "worktree", "238", "first")))

    def test_pr_requires_explicit_token(self):
        env = {"PATH": self._fake_gh() + os.pathsep + os.environ["PATH"], "GH_TOKEN": ""}
        p = self.script("worktree-add.sh", self.ws, "--pr", "7", env=env)
        self.assertEqual(p.returncode, 1)
        self.assertIn("GH_TOKEN", p.stderr)


if __name__ == "__main__":
    unittest.main()
