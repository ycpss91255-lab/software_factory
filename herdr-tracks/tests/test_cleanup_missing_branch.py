import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import cleanup  # noqa: E402
from test_cleanup import mkplan  # noqa: E402
from test_cleanup_closed import FakeGit, git  # noqa: E402
from test_cleanup_team_close import FakeEnv  # noqa: E402

BRANCH = "feat/7-demo"


class CheckTest(unittest.TestCase):
    def check(self, git, isdir, **kw):
        return cleanup.check_closed_unmerged("<ws>", BRANCH, git, isdir=lambda p: isdir, **kw)

    def test_no_local_branch_and_no_worktree_has_no_problems(self):
        g = FakeGit(local="")
        self.assertEqual(self.check(g, isdir=False), [])
        self.assertFalse([c for c in g.calls if "ls-remote" in c])

    def test_no_local_branch_but_worktree_still_there_is_refused(self):
        probs = self.check(FakeGit(local=""), isdir=True)
        self.assertTrue([x for x in probs if "worktree" in x])

    def test_unpushed_local_tip_is_still_refused(self):
        self.assertTrue([x for x in self.check(FakeGit(local="bbb", remote="aaa"), isdir=False) if "遠端" in x])


class LocalGoneTest(unittest.TestCase):
    def test_gone_when_neither_branch_nor_worktree_exists(self):
        self.assertTrue(cleanup.local_branch_gone("<ws>", BRANCH, FakeGit(local=""), isdir=lambda p: False))

    def test_not_gone_when_the_branch_exists(self):
        self.assertFalse(cleanup.local_branch_gone("<ws>", BRANCH, FakeGit(), isdir=lambda p: False))

    def test_not_gone_when_the_worktree_exists(self):
        self.assertFalse(cleanup.local_branch_gone("<ws>", BRANCH, FakeGit(local=""), isdir=lambda p: True))


class PlanTest(unittest.TestCase):
    def test_gone_branch_is_skipped_instead_of_pruned(self):
        p = mkplan(pr_state="CLOSED", closed_unmerged=True, branch_gone=True)
        self.assertTrue(p["allowed"])
        self.assertFalse([i for i in p["items"] if i["kind"] == "worktree"])
        self.assertTrue([s for s in p["skipped"] if BRANCH in s["what"]])

    def test_merged_pr_ignores_the_flag(self):
        p = mkplan(pr_state="MERGED", branch_gone=True)
        self.assertTrue([i for i in p["items"] if i["kind"] == "worktree"])


class RealGitTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ws = os.path.join(d.name, "p_ws")
        remote = os.path.join(d.name, "remote.git")
        os.makedirs(self.ws)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True)
        self.src = os.path.join(self.ws, "src")
        subprocess.run(["git", "clone", "-q", remote, self.src], check=True, capture_output=True)
        git(self.src, "commit", "-q", "--allow-empty", "-m", "init")
        git(self.src, "push", "-q", "origin", "HEAD:main")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(os.path.dirname(self.wt))
        git(self.src, "worktree", "add", "-q", "-b", BRANCH, self.wt)
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "work")
        git(self.wt, "push", "-q", "origin", BRANCH)

    def test_branch_and_worktree_already_removed_is_allowed(self):
        git(self.src, "worktree", "remove", "--force", self.wt)
        git(self.src, "branch", "-D", BRANCH)
        self.assertEqual(cleanup.check_closed_unmerged(self.ws, BRANCH, cleanup._run), [])
        self.assertTrue(cleanup.local_branch_gone(self.ws, BRANCH, cleanup._run))

    def test_detached_worktree_without_branch_is_refused(self):
        git(self.wt, "checkout", "-q", "--detach")
        git(self.src, "branch", "-D", BRANCH)
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "unpushed")
        self.assertTrue(cleanup.check_closed_unmerged(self.ws, BRANCH, cleanup._run))
        self.assertFalse(cleanup.local_branch_gone(self.ws, BRANCH, cleanup._run))


class GoneEnv(FakeEnv):
    def __call__(self, cmd, env=None, timeout=120, stdout_only=False):
        if cmd[0] == "git" and "rev-parse" in cmd:
            self.calls.append(list(cmd))
            return 128, ""
        return super().__call__(cmd, env, timeout, stdout_only)


class MainFlowTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = self._t.name

    def test_agents_phase_closes_the_team_when_the_local_branch_is_gone(self):
        env = GoneEnv(self.tmp)
        rc, out = env.main("--closed-unmerged", "--phase", "agents")
        self.assertEqual(rc, 0, out)
        self.assertEqual(env.names(), ["i7-claude-lead"])

    def test_rest_phase_does_not_run_prune_for_a_gone_branch(self):
        env = GoneEnv(self.tmp)
        rc, out = env.main("--closed-unmerged", "--phase", "rest")
        self.assertEqual(rc, 0, out)
        self.assertFalse([c for c in env.calls if c[0] == "bash"])
        res = json.loads(out)
        self.assertFalse([r for r in res["results"] if r["status"] == "failed"], res)
        self.assertTrue([s for s in res["skipped"] if BRANCH in s["what"]])


if __name__ == "__main__":
    unittest.main()
