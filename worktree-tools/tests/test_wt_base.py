"""預設分支不寫死 main（#185）：沒有 WT_BASE 時取 origin/HEAD；取不到報錯；WT_BASE 可覆寫。"""
import os
import re
import unittest

from helpers import SCRIPTS, WsCase, git, run


class AgentDefaultCase(WsCase):
    """遠端預設分支為 agent，且完全沒有 main（模擬 software_factory）。"""

    def setUp(self):
        super().setUp()
        git(self.src, "checkout", "-q", "-b", "agent")
        git(self.src, "push", "-q", "-u", "origin", "agent")
        run(["git", "--git-dir", self.remote, "symbolic-ref", "HEAD", "refs/heads/agent"])
        git(self.src, "branch", "-q", "-D", "main")
        git(self.src, "push", "-q", "origin", "--delete", "main")
        git(self.src, "remote", "set-head", "origin", "agent")
        git(self.src, "fetch", "-q", "--prune", "origin")


class AddBaseTest(AgentDefaultCase):
    def test_add_uses_origin_head_when_no_wt_base(self):
        p = self.script("worktree-add.sh", self.ws, "feat/1-x")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(p.stdout.strip()))
        self.assertEqual(git(p.stdout.strip(), "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "feat/1-x")

    def test_add_wt_base_overrides(self):
        p = self.script("worktree-add.sh", self.ws, "feat/2-y", env={"WT_BASE": "agent"})
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_add_unknown_wt_base_fails(self):
        p = self.script("worktree-add.sh", self.ws, "feat/3-z", env={"WT_BASE": "nope"})
        self.assertEqual(p.returncode, 1)

    def test_add_without_origin_head_reports_how_to_fix(self):
        git(self.src, "remote", "set-head", "origin", "-d")
        p = self.script("worktree-add.sh", self.ws, "feat/4-w")
        self.assertEqual(p.returncode, 1)
        self.assertIn("WT_BASE", p.stderr)
        self.assertNotIn("找不到本機 main", p.stderr)


class PruneBaseTest(AgentDefaultCase):
    def test_prune_detects_merged_into_default_branch(self):
        p = self.script("worktree-add.sh", self.ws, "feat/5-m")
        self.assertEqual(p.returncode, 0, p.stderr)
        path = p.stdout.strip()
        self.commit(path, "f-m", "x")
        git(path, "push", "-q", "origin", "feat/5-m")
        git(self.src, "merge", "-q", "--no-ff", "-m", "merge feat/5-m", "feat/5-m")
        git(self.src, "push", "-q", "origin", "agent")
        q = self.script("worktree-prune.sh", self.ws)
        self.assertEqual(q.returncode, 0, q.stderr)
        self.assertFalse(os.path.exists(path))

    def test_prune_without_origin_head_fails_clearly(self):
        git(self.src, "remote", "set-head", "origin", "-d")
        q = self.script("worktree-prune.sh", self.ws)
        self.assertEqual(q.returncode, 1)
        self.assertIn("WT_BASE", q.stderr)


class NoHardcodedMainTest(unittest.TestCase):
    def test_scripts_do_not_default_to_main(self):
        for name in ("worktree-add.sh", "worktree-prune.sh"):
            with open(os.path.join(SCRIPTS, name), encoding="utf-8") as f:
                txt = f.read()
            self.assertIsNone(re.search(r"WT_BASE:-main", txt), f"{name} 仍寫死 main 預設")


if __name__ == "__main__":
    unittest.main()
