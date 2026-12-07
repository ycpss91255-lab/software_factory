import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import cleanup  # noqa: E402
from test_cleanup_closed import git  # noqa: E402
from test_cleanup_team_close import FakeEnv  # noqa: E402

BRANCH = "feat/7-demo"


class FakeGit:
    def __init__(self, local="aaa", remote="", in_base=False, origin_head="origin/agent"):
        self.local, self.remote, self.in_base, self.origin_head = local, remote, in_base, origin_head
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        if "rev-parse" in cmd:
            return (0, self.local) if self.local else (128, "unknown revision")
        if "ls-remote" in cmd:
            return 0, f"{self.remote}\trefs/heads/{BRANCH}" if self.remote else ""
        if "symbolic-ref" in cmd:
            return (0, self.origin_head) if self.origin_head else (1, "")
        if "merge-base" in cmd:
            return (0, "") if self.in_base and cmd[-1] == "refs/remotes/origin/agent" else (1, "")
        if "status" in cmd:
            return 0, ""
        return 1, "?"

    def ancestry_checks(self):
        return [c for c in self.calls if "merge-base" in c]


def check(g, **kw):
    return cleanup.check_closed_unmerged("<ws>", BRANCH, g, isdir=lambda p: False, **kw)


class FakeGitTest(unittest.TestCase):
    def test_tip_in_remote_base_without_remote_branch_is_allowed(self):
        g = FakeGit(in_base=True)
        self.assertEqual(check(g, base="agent"), [])
        self.assertEqual(g.ancestry_checks(), [["git", "-C", "<ws>/src", "merge-base", "--is-ancestor", "aaa",
                                                "refs/remotes/origin/agent"]])

    def test_tip_in_remote_base_with_no_pr_uses_the_remote_default_branch(self):
        g = FakeGit(in_base=True)
        self.assertEqual(check(g, no_pr=True), [])

    def test_unpushed_commit_not_in_base_is_still_refused(self):
        probs = check(FakeGit(in_base=False), base="agent")
        self.assertTrue(any("本機 tip 不在遠端" in x for x in probs))

    def test_tip_different_from_remote_branch_and_not_in_base_is_still_refused(self):
        probs = check(FakeGit(local="bbb", remote="aaa", in_base=False), base="agent")
        self.assertTrue(any("本機 tip 不在遠端" in x for x in probs))

    def test_unknown_default_branch_refuses_instead_of_guessing(self):
        probs = check(FakeGit(in_base=True, origin_head=""), no_pr=True)
        self.assertTrue(any("本機 tip 不在遠端" in x for x in probs))

    def test_pushed_tip_needs_no_ancestry_check(self):
        g = FakeGit(remote="aaa")
        self.assertEqual(check(g, base="agent"), [])
        self.assertEqual(g.ancestry_checks(), [])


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
        git(self.src, "commit", "-q", "--allow-empty", "-m", "base moved")
        git(self.src, "push", "-q", "origin", "HEAD:main")
        git(self.src, "remote", "set-head", "origin", "main")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(os.path.dirname(self.wt))
        git(self.src, "worktree", "add", "-q", "-b", BRANCH, self.wt, "HEAD~1")

    def check(self, **kw):
        return cleanup.check_closed_unmerged(self.ws, BRANCH, cleanup._run, **kw)

    def test_branch_without_own_commits_is_allowed(self):
        self.assertEqual(self.check(base="main"), [])

    def test_branch_without_own_commits_and_no_pr_is_allowed(self):
        self.assertEqual(self.check(no_pr=True), [])

    def test_one_unpushed_commit_is_refused(self):
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "work")
        self.assertTrue([x for x in self.check(base="main") if "本機 tip 不在遠端" in x])

    def test_tip_different_from_remote_branch_is_refused(self):
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "pushed")
        git(self.wt, "push", "-q", "origin", BRANCH)
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "unpushed")
        self.assertTrue([x for x in self.check(base="main") if "本機 tip 不在遠端" in x])


class AncestorEnv(FakeEnv):
    def __init__(self, tmp, in_base, pr_state="CLOSED"):
        super().__init__(tmp, pr_state=pr_state)
        self.in_base = in_base

    def __call__(self, cmd, env=None, timeout=120, stdout_only=False):
        if cmd[0] == "git" and "ls-remote" in cmd:
            self.calls.append(list(cmd))
            return 0, ""
        if cmd[0] == "git" and "merge-base" in cmd and "--is-ancestor" in cmd and cmd[-1] != "m" * 40:
            self.calls.append(list(cmd))
            return (0, "") if self.in_base and cmd[-1] == "refs/remotes/origin/agent" else (1, "")
        return super().__call__(cmd, env, timeout, stdout_only)


class MainFlowTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = self._t.name

    def test_closed_pr_branch_without_own_commits_closes_the_team(self):
        env = AncestorEnv(self.tmp, in_base=True)
        rc, out = env.main("--closed-unmerged", "--phase", "agents")
        self.assertEqual(rc, 0, out)
        self.assertEqual(env.names(), ["i7-claude-lead"])

    def test_abandon_without_pr_branch_without_own_commits_closes_the_team(self):
        env = AncestorEnv(self.tmp, in_base=True, pr_state="NONE")
        rc, out = env.main("--pr", "0", "--closed-unmerged", "--phase", "agents")
        self.assertEqual(rc, 0, out)
        self.assertEqual(env.names(), ["i7-claude-lead"])

    def test_unpushed_commit_still_blocks_and_closes_nothing(self):
        env = AncestorEnv(self.tmp, in_base=False)
        rc, out = env.main("--closed-unmerged", "--phase", "agents")
        self.assertEqual(rc, 1)
        self.assertIn("本機 tip 不在遠端", json.loads(out)["reason"])
        self.assertEqual(env.names(), ["i7-claude-lead", "i7-codex-builder"])


if __name__ == "__main__":
    unittest.main()
