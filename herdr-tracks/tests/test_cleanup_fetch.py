"""PR 已合併時先 fetch 再判定（#372）：以 forge 的合併 commit 為準；fetch 失敗或合併 commit 對不上就不刪 worktree 與分支並回報原因。
確認合併後把 src 的本機 base 快轉（--ff-only，src 須在 base 且無未提交變更），再由 prune 以 branch -d 刪除；不用 -D。"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import cleanup  # noqa: E402
from test_cleanup_integration import GIT, PRUNE, git, make_ws  # noqa: E402

PR = {"state": "MERGED", "baseRefName": "agent", "mergeCommit": {"oid": "m" * 40}}


class FakeGit:
    def __init__(self, fail=(), head="agent", status=""):
        self.calls, self.fail, self.head, self.status = [], fail, head, status

    def __call__(self, cmd):
        self.calls.append(cmd)
        sub = next((x for x in cmd if x in ("fetch", "merge-base", "rev-parse", "symbolic-ref", "status", "merge")), "")
        if sub in self.fail:
            return 1, f"{sub} failed"
        out = {"rev-parse": "t" * 40, "symbolic-ref": self.head, "status": self.status}.get(sub, "")
        return 0, out

    def ff_calls(self):
        return [c for c in self.calls if "merge" in c and "--ff-only" in c]


class MergeCheckTest(unittest.TestCase):
    def test_fetch_happens_before_any_merge_decision(self):
        g = FakeGit()
        self.assertEqual(cleanup.merge_problems("<ws>", "feat/7-demo", PR, g), [])
        self.assertIn("fetch", g.calls[0])
        self.assertIn("+refs/heads/agent:refs/remotes/origin/agent", g.calls[0])
        self.assertTrue(any("merge-base" in c and "m" * 40 in c for c in g.calls[1:]))

    def test_fetch_failure_blocks_with_reason(self):   # 繞過測試：fetch 失敗不刪除
        g = FakeGit(fail=("fetch",))
        probs = cleanup.merge_problems("<ws>", "feat/7-demo", PR, g)
        self.assertTrue(probs and "fetch" in probs[0])
        self.assertEqual(len(g.calls), 1)

    def test_merge_commit_not_on_base_blocks(self):
        probs = cleanup.merge_problems("<ws>", "feat/7-demo", PR, FakeGit(fail=("merge-base",)))
        self.assertTrue(probs)

    def test_missing_merge_commit_blocks(self):
        probs = cleanup.merge_problems("<ws>", "feat/7-demo", {"state": "MERGED", "baseRefName": "agent"}, FakeGit())
        self.assertTrue(probs)

    def test_fetch_uses_in_process_credential_helper_only(self):
        g = FakeGit()
        cleanup.merge_problems("<ws>", "feat/7-demo", PR, g)
        cmd = " ".join(g.calls[0])
        self.assertIn("credential.helper=", cmd)
        self.assertIn("$GH_TOKEN", cmd)   # token 只經環境變數，不出現在參數

    def test_fast_forwards_local_base_after_merge_is_confirmed(self):
        g = FakeGit()
        self.assertEqual(cleanup.merge_problems("<ws>", "feat/7-demo", PR, g), [])
        ff = g.ff_calls()
        self.assertEqual(len(ff), 1)
        self.assertIn("refs/remotes/origin/agent", ff[0])
        self.assertGreater(g.calls.index(ff[0]), max(i for i, c in enumerate(g.calls) if "merge-base" in c))

    def test_src_not_on_base_blocks_without_fast_forward(self):   # 繞過測試：src 不在 base 不快轉、不刪除
        g = FakeGit(head="feat/other")
        probs = cleanup.merge_problems("<ws>", "feat/7-demo", PR, g)
        self.assertTrue(probs and "agent" in probs[0])
        self.assertEqual(g.ff_calls(), [])

    def test_dirty_src_blocks_without_fast_forward(self):   # 繞過測試：src 有未提交變更不快轉、不刪除
        g = FakeGit(status=" M README")
        self.assertTrue(cleanup.merge_problems("<ws>", "feat/7-demo", PR, g))
        self.assertEqual(g.ff_calls(), [])

    def test_fast_forward_failure_blocks(self):
        g = FakeGit(fail=("merge",))
        probs = cleanup.merge_problems("<ws>", "feat/7-demo", PR, g)
        self.assertTrue(probs and "快轉" in probs[0])

    def test_dry_run_checks_but_does_not_fast_forward(self):
        g = FakeGit()
        self.assertEqual(cleanup.merge_problems("<ws>", "feat/7-demo", PR, g, fast_forward=False), [])
        self.assertEqual(g.ff_calls(), [])

    def test_plan_blocks_worktree_and_keeps_other_items(self):
        p = cleanup.plan(7, "MERGED", [], [], "<ws>", "feat/7-demo", "<prune>", trust_script="<trust.py>",
                         merge_problems=["git fetch origin agent 失敗"])
        wt = [i for i in p["items"] if i["kind"] == "worktree"][0]
        self.assertIn("fetch", wt["blocked"])
        self.assertFalse([i for i in p["items"] if i["kind"] == "trust"])
        calls = []
        r = cleanup.execute(p, lambda c: (calls.append(c), (0, ""))[1], dry_run=False)
        self.assertEqual(calls, [])                       # 不執行 worktree-prune
        res = [x for x in r["results"] if x["kind"] == "worktree"][0]
        self.assertEqual(res["status"], "failed")
        self.assertIn("fetch", res["output"])

    def test_unmerged_pr_is_not_cleaned(self):   # 繞過測試：PR 未合併不刪除
        p = cleanup.plan(7, "OPEN", [], [], "<ws>", "feat/7-demo", "<prune>", merge_problems=[])
        self.assertFalse(p["allowed"])


@unittest.skipUnless(os.path.exists(PRUNE), "需要 worktree-tools")
class StaleRefIntegrationTest(unittest.TestCase):
    def test_stale_local_refs_but_pr_merged_deletes_worktree_and_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, src = make_ws(tmp)
            bare = os.path.join(tmp, "remote.git")
            wt = os.path.join(ws, "worktree", "7", "demo")
            os.makedirs(os.path.dirname(wt))
            git(src, "worktree", "add", "-q", "-b", "feat/7-demo", wt, "main")
            git(wt, "commit", "--allow-empty", "-m", "work")
            git(wt, "push", "-q", "origin", "feat/7-demo")
            forge = os.path.join(tmp, "forge")
            subprocess.run(["git", "clone", "-q", bare, forge], check=True, capture_output=True)
            git(forge, "merge", "-q", "--no-ff", "-m", "merge PR", "origin/feat/7-demo")
            git(forge, "push", "-q", "origin", "HEAD:main")
            oid = subprocess.run([*GIT, "rev-parse", "HEAD"], cwd=forge, check=True, capture_output=True, text=True).stdout.strip()
            pr = {"state": "MERGED", "baseRefName": "main", "mergeCommit": {"oid": oid}}
            probs = cleanup.merge_problems(ws, "feat/7-demo", pr, cleanup._run)   # src 的 main 與 origin/main 都過期
            self.assertEqual(probs, [])
            local = subprocess.run([*GIT, "rev-parse", "main"], cwd=src, capture_output=True, text=True).stdout.strip()
            self.assertEqual(local, oid)                                  # 本機 main 已快轉到合併 commit
            p = cleanup.plan(7, "MERGED", [], [], ws, "feat/7-demo", PRUNE, merge_problems=probs)
            r = cleanup.execute(p, cleanup._run, dry_run=False)
            self.assertEqual([x["status"] for x in r["results"] if x["kind"] == "worktree"], ["done"], r)
            self.assertFalse(os.path.exists(wt))
            branches = subprocess.run([*GIT, "branch", "--list", "feat/7-demo"], cwd=src, capture_output=True, text=True).stdout
            self.assertEqual(branches.strip(), "")


class MainWiringTest(unittest.TestCase):
    """main() 層級：PR 已合併時 fetch 一定在 worktree-prune 之前；fetch 失敗就不呼叫 prune、結束碼 1。"""

    def run_main(self, fetch_rc):
        calls = []

        def fake(cmd, env=None, timeout=120, stdout_only=False):
            calls.append(list(cmd))
            if cmd[0] == "herdr":
                key = "agents" if cmd[1] == "agent" else "tabs"
                return 0, '{"result": {"%s": []}}' % key
            if cmd[:3] == ["gh", "auth", "token"]:
                return 0, "tok"
            if cmd[:3] == ["gh", "pr", "view"]:
                return 0, '{"state": "MERGED", "headRefOid": "abc", "baseRefName": "agent", "mergeCommit": {"oid": "%s"}}' % ("m" * 40)
            if cmd[:3] == ["gh", "issue", "view"]:
                return 0, '{"state": "OPEN"}'
            if "fetch" in cmd:
                return fetch_rc, "" if fetch_rc == 0 else "fatal: unable to access"
            if cmd[0] == "git":
                return 0, "t" * 40 if "rev-parse" in cmd else ("agent" if "symbolic-ref" in cmd else "")
            return 0, "已刪除：x"
        saved = cleanup._run, cleanup._json_run, cleanup._step_run
        cleanup._run = fake
        cleanup._json_run = lambda cmd, env=None, timeout=120: fake(cmd)
        cleanup._step_run = lambda cmd: fake(cmd)
        try:
            with tempfile.TemporaryDirectory() as tmp, open(os.devnull, "w") as null:
                old, sys.stdout = sys.stdout, null
                try:
                    rc = cleanup.main(["--issue", "7", "--pr", "12", "--repo", "o/r", "--gh-user", "adm", "--ws", os.path.join(tmp, "d_ws"),
                                       "--branch", "feat/7-demo", "--prune", "<prune>", "--execute"])
                finally:
                    sys.stdout = old
        finally:
            cleanup._run, cleanup._json_run, cleanup._step_run = saved
        return rc, calls

    def test_fetch_runs_before_prune(self):
        rc, calls = self.run_main(0)
        fetch = next(i for i, c in enumerate(calls) if "fetch" in c)
        prune = next(i for i, c in enumerate(calls) if c[:2] == ["bash", "<prune>"])
        self.assertLess(fetch, prune)

    def test_fast_forward_runs_before_prune(self):
        rc, calls = self.run_main(0)
        ff = next(i for i, c in enumerate(calls) if "--ff-only" in c)
        prune = next(i for i, c in enumerate(calls) if c[:2] == ["bash", "<prune>"])
        self.assertLess(ff, prune)
        self.assertFalse([c for c in calls if "-D" in c])

    def test_fetch_failure_skips_prune_and_fails(self):   # 繞過測試：fetch 失敗不刪除
        rc, calls = self.run_main(128)
        self.assertEqual(rc, 1)
        self.assertFalse([c for c in calls if c[:1] == ["bash"]])


if __name__ == "__main__":
    unittest.main()
