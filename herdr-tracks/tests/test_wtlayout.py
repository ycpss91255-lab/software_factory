"""worktree 佈局共用規則（#238）：<ws>/worktree/<issue>/<slug>，與 worktree-add.sh 的推導一致；舊的 .worktree/<分支> 仍可定位。"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import wtlayout  # noqa: E402

ADD = os.path.abspath(os.path.join(HERE, "..", "..", "worktree-tools", "scripts", "worktree-add.sh"))
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@users.noreply.github.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@users.noreply.github.com", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


class ParseBranchTest(unittest.TestCase):
    def test_issue_and_slug_from_branch(self):
        self.assertEqual(wtlayout.parse_branch("fix/1073-review"), ("1073", "review"))
        self.assertEqual(wtlayout.parse_branch("feat/238-worktree-layout"), ("238", "worktree-layout"))

    def test_description_slash_becomes_dash_and_missing_description_uses_type(self):
        self.assertEqual(wtlayout.parse_branch("feat/5-part/one"), ("5", "part-one"))
        self.assertEqual(wtlayout.parse_branch("fix/42"), ("42", "fix"))

    def test_unnumbered_branch_is_none(self):
        for b in ("main", "feat/foo", "fix-42", "chore/x-1"):
            self.assertIsNone(wtlayout.parse_branch(b), b)


class PathTest(unittest.TestCase):
    def test_new_path_has_exactly_two_levels(self):
        self.assertEqual(wtlayout.new_path("/w/p_ws", "fix/1073-review"), "/w/p_ws/worktree/1073/review")

    def test_new_path_falls_back_to_given_issue(self):
        self.assertEqual(wtlayout.new_path("/w/p_ws", "feat/foo-bar", issue=9), "/w/p_ws/worktree/9/foo-bar")

    def test_new_path_without_any_issue_is_an_error(self):
        with self.assertRaises(ValueError):
            wtlayout.new_path("/w/p_ws", "feat/foo")

    def test_legacy_path(self):
        self.assertEqual(wtlayout.legacy_path("/w/p_ws", "feat/7-demo"), "/w/p_ws/.worktree/feat-7-demo")

    def test_locate_prefers_new_then_existing_legacy_then_new(self):
        new, old = "/w/p_ws/worktree/7/demo", "/w/p_ws/.worktree/feat-7-demo"
        self.assertEqual(wtlayout.locate("/w/p_ws", "feat/7-demo", isdir=lambda p: p in (new, old)), new)
        self.assertEqual(wtlayout.locate("/w/p_ws", "feat/7-demo", isdir=lambda p: p == old), old)
        self.assertEqual(wtlayout.locate("/w/p_ws", "feat/7-demo", isdir=lambda p: False), new)

    def test_is_conforming(self):
        ws = "/w/p_ws"
        for ok in ("/w/p_ws/worktree/238/layout", "/w/p_ws/worktree/adr-0010/draft"):
            self.assertTrue(wtlayout.is_conforming(ws, ok), ok)
        for bad in ("/w/p_ws/.worktree/feat-1", "/w/p_ws/worktree/238", "/w/p_ws/worktree/238/a/b", "/w/p_ws/worktree/../x/y",
                    "/w/p_ws/src", "/w/other/worktree/1/a", "worktree/1/a"):
            self.assertFalse(wtlayout.is_conforming(ws, bad), bad)


class ParityWithAddScriptTest(unittest.TestCase):
    """Python 的推導必須與 worktree-add.sh 完全一致（同一規則的兩個實作）。"""

    def test_paths_match_the_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, src, remote = (os.path.join(tmp, "p_ws"), os.path.join(tmp, "p_ws", "src"), os.path.join(tmp, "r.git"))
            env = dict(os.environ, **GIT_ENV)
            os.makedirs(ws)
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True, env=env)
            subprocess.run(["git", "clone", "-q", remote, src], check=True, env=env, capture_output=True)
            subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "i"], cwd=src, check=True, env=env)
            subprocess.run(["git", "push", "-q", "origin", "HEAD:main"], cwd=src, check=True, env=env)
            subprocess.run(["git", "remote", "set-head", "origin", "main"], cwd=src, check=True, env=env)
            for br in ("fix/1073-review", "feat/238-worktree-layout", "feat/5-part/one", "fix/42"):
                p = subprocess.run(["bash", ADD, ws, br], capture_output=True, text=True, env=dict(env, WT_BASE="main"))
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(p.stdout.strip(), wtlayout.new_path(ws, br), br)


if __name__ == "__main__":
    unittest.main()
