import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import cleanup  # noqa: E402
from test_cleanup_integration import PRUNE, git, make_ws  # noqa: E402

TRUST = "import sys\nopen(sys.argv[sys.argv.index('--path') + 1] + '.trust-removed', 'w').close()\n"


@unittest.skipUnless(os.path.exists(PRUNE), "需要 worktree-tools")
class KeptWorktreeTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = self._t.name
        self.ws, self.src = make_ws(self.tmp)
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(os.path.dirname(self.wt))
        git(self.src, "worktree", "add", "-q", "-b", "feat/7-demo", self.wt, "main")
        git(self.src, "merge", "-q", "--no-ff", "feat/7-demo", "-m", "merge")
        git(self.src, "push", "-q", "origin", "main")
        with open(os.path.join(self.wt, "dirty.txt"), "w") as f:
            f.write("x")
        self.trust = os.path.join(self.tmp, "trust.py")
        with open(self.trust, "w") as f:
            f.write(TRUST)

    def run_cleanup(self):
        p = cleanup.plan(7, "MERGED", [], [], self.ws, "feat/7-demo", PRUNE, trust_script=self.trust)
        return cleanup.execute(p, cleanup._run, dry_run=False)

    def test_kept_worktree_is_failed_not_done(self):
        res = self.run_cleanup()
        self.assertTrue(os.path.isfile(os.path.join(self.wt, "dirty.txt")))
        self.assertEqual([r["status"] for r in res["results"] if r["kind"] == "worktree"], ["failed"])

    def test_kept_worktree_keeps_its_trust_record(self):
        res = self.run_cleanup()
        self.assertFalse(os.path.exists(self.wt + ".trust-removed"))
        self.assertEqual([r for r in res["results"] if r["kind"] == "trust" and r["status"] == "done"], [])
        self.assertTrue(any("信任" in s["what"] for s in res["skipped"]))

    def test_comment_block_is_failed_when_the_worktree_is_kept(self):
        body = cleanup.render_comment(7, 12, "abc1234", self.run_cleanup(), self.ws)
        self.assertIn('"status": "failed"', body)
        self.assertNotIn("已清理的 資料夾信任記錄", body)


@unittest.skipUnless(os.path.exists(PRUNE), "需要 worktree-tools")
class GoneWorktreeTest(unittest.TestCase):
    def test_trust_is_still_removed_on_rerun_after_the_worktree_is_already_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, _ = make_ws(tmp)
            gone = os.path.join(ws, "worktree", "7", "demo")
            trust = os.path.join(tmp, "trust.py")
            with open(trust, "w") as f:
                f.write("import sys\nopen(sys.argv[0] + '.ran', 'w').close()\n")
            p = cleanup.plan(7, "MERGED", [], [], ws, "feat/7-demo", PRUNE, trust_script=trust)
            res = cleanup.execute(p, cleanup._run, dry_run=False)
            self.assertFalse(os.path.exists(gone))
            self.assertTrue(os.path.exists(trust + ".ran"))
            self.assertEqual([r["status"] for r in res["results"] if r["kind"] == "trust"], ["done"])


if __name__ == "__main__":
    unittest.main()
