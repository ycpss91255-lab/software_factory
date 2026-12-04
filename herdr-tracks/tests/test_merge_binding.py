"""合併綁定驗收對象（#313）：驗收記下 repo、PR 編號、base、完整 head SHA；合併前全部比對，任一不符回到驗收；
合併帶 --match-head-commit；預檢檢查目標分支的 ruleset 要求 merge queue 與 merge commit。以假 gh 測試，不連 GitHub。"""
import json
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import lead  # noqa: E402
import lead_io  # noqa: E402
import preflight  # noqa: E402
from test_lead_io import FakeRun, mk  # noqa: E402
import test_lead_run as tlr  # noqa: E402

SHA = "a" * 40
NEW_SHA = "b" * 40
BRANCH = "feat/7-demo"
BIND = {"repo": "org/repo", "pr": 12, "base": "agent", "head_sha": SHA}


def pr_list(*prs):
    return json.dumps([{"number": n, "state": "OPEN", "body": "Closes #7", "headRefOid": sha, "headRefName": BRANCH}
                       for n, sha in prs])


def view(state="OPEN", sha=SHA, base="agent", head_ref=BRANCH, number=12):
    return 0, json.dumps({"number": number, "state": state, "baseRefName": base, "headRefOid": sha,
                          "headRefName": head_ref})


def io_for(views, prs=((12, SHA),), merge_rc=0, merge_out=""):
    r = FakeRun()
    r.on("gh", "pr", "list", out=pr_list(*prs))
    r.on("gh", "pr", "merge", rc=merge_rc, out=merge_out)
    r.on("gh", "pr", "view", seq=views)
    io, _ = mk(r)
    io.branch = BRANCH
    return io, r


def merges(r):
    return [c for c in r.cmds() if c[:3] == ["gh", "pr", "merge"]]


class MergeBindingTest(unittest.TestCase):
    def test_merge_matches_full_head_commit(self):
        io, r = io_for([view(), view(state="MERGED")])
        res = io.merge(7, BIND)
        self.assertEqual(res["pr"], 12)
        m = merges(r)
        self.assertEqual(len(m), 1)
        self.assertEqual(m[0][3], "12")
        self.assertIn("--merge", m[0])
        self.assertEqual(m[0][m[0].index("--match-head-commit") + 1], SHA)

    def test_queued_then_merged(self):
        # agent 分支走 merge queue：gh pr merge 只是排入佇列，PR 先維持 OPEN，之後才變 MERGED
        io, r = io_for([view(), view(), view(), view(state="MERGED")])
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(merges(r)), 1)

    def test_without_binding_refuses(self):
        io, r = io_for([view()])
        with self.assertRaises(lead_io.MergeError):
            io.merge(7)
        self.assertEqual(merges(r), [])

    def test_new_commit_after_verify_returns_to_verify(self):
        io, r = io_for([view(sha=NEW_SHA)], prs=((12, NEW_SHA),))
        with self.assertRaises(lead_io.StaleVerificationError):
            io.merge(7, BIND)
        self.assertEqual(merges(r), [])

    def test_base_changed_after_verify_returns_to_verify(self):
        io, r = io_for([view(base="main")])
        with self.assertRaises(lead_io.StaleVerificationError):
            io.merge(7, BIND)
        self.assertEqual(merges(r), [])

    def test_other_pr_on_same_branch_returns_to_verify(self):
        io, r = io_for([view(number=13)], prs=((13, SHA),))
        with self.assertRaises(lead_io.StaleVerificationError):
            io.merge(7, BIND)
        self.assertEqual(merges(r), [])

    def test_two_open_prs_on_same_branch_refused(self):
        io, r = io_for([view()], prs=((12, SHA), (13, SHA)))
        with self.assertRaises(lead_io.MergeError):
            io.merge(7, BIND)
        self.assertEqual(merges(r), [])

    def test_other_repo_returns_to_verify(self):
        io, r = io_for([view()])
        with self.assertRaises(lead_io.StaleVerificationError):
            io.merge(7, dict(BIND, repo="org/other"))
        self.assertEqual(merges(r), [])

    def test_short_sha_binding_refused(self):
        io, r = io_for([view()])
        with self.assertRaises(lead_io.MergeError):
            io.merge(7, dict(BIND, head_sha=SHA[:12]))
        self.assertEqual(merges(r), [])

    def test_head_moves_while_queued_returns_to_verify(self):
        io, r = io_for([view(), view(), view(sha=NEW_SHA)])
        with self.assertRaises(lead_io.StaleVerificationError):
            io.merge(7, BIND)

    def test_merged_with_other_head_is_not_success(self):
        io, r = io_for([view(), view(state="MERGED", sha=NEW_SHA)])
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertNotIsInstance(cm.exception, lead_io.StaleVerificationError)

    def test_merge_rejected_because_head_moved_returns_to_verify(self):
        io, r = io_for([view(), view(sha=NEW_SHA)], merge_rc=1, merge_out="Head branch was modified")
        with self.assertRaises(lead_io.StaleVerificationError):
            io.merge(7, BIND)

    def test_milestone_to_main_needs_human(self):
        b = dict(BIND, base="main")
        io, r = io_for([view(base="main", head_ref="milestone/v1.2.0")])
        io.branch = None
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, b)
        self.assertIn("人類", str(cm.exception))
        self.assertEqual(merges(r), [])

    def test_pr_binding_reads_full_sha(self):
        io, r = io_for([view()])
        self.assertEqual(io.pr_binding(12), dict(BIND, head_ref=BRANCH))


class FakeIO:
    def __init__(self, merges_):
        self.merges, self.log, self.comments = list(merges_), [], []

    def issue_url(self, issue):
        return "https://example.invalid/org/repo/issues/7"

    def verify(self, issue):
        self.log.append("verify")
        return {"gates_ok": True, "review": "pass", "binding": dict(BIND)}

    def fix(self, issue, feedback):
        self.log.append("fix")

    def record_decision(self, issue, d):
        pass

    def merge(self, issue, binding=None):
        self.log.append(("merge", binding and binding["head_sha"]))
        m = self.merges.pop(0)
        if isinstance(m, Exception):
            raise m
        return m

    def cleanup(self, issue):
        self.log.append("cleanup")

    def comment(self, issue, body):
        self.comments.append(body)
        return "https://example.invalid/c"

    def add_label(self, issue, label):
        self.log.append(("label", label))

    def notify(self, line):
        pass


class LeadReverifyTest(unittest.TestCase):
    def test_binding_passed_to_merge(self):
        io = FakeIO([{"pr": 12, "head_sha": SHA[:12]}])
        self.assertEqual(lead.run_issue(7, io)["status"], "done")
        self.assertIn(("merge", SHA), io.log)

    def test_stale_binding_goes_back_to_verify(self):
        io = FakeIO([lead_io.StaleVerificationError("head 變了"), {"pr": 12, "head_sha": SHA[:12]}])
        self.assertEqual(lead.run_issue(7, io)["status"], "done")
        self.assertEqual([x for x in io.log if x == "verify" or (isinstance(x, tuple) and x[0] == "merge")],
                         ["verify", ("merge", SHA), "verify", ("merge", SHA)])
        self.assertNotIn("fix", io.log)

    def test_stale_repeatedly_escalates(self):
        io = FakeIO([lead_io.StaleVerificationError("head 變了")] * 10)
        res = lead.run_issue(7, io, max_failures=3)
        self.assertEqual(res["status"], "blocked")
        self.assertNotIn("cleanup", io.log)


class RunnerBindingTest(unittest.TestCase):
    class IO(tlr.FakeIO):
        def __init__(self, base="agent", head_ref=BRANCH):
            super().__init__()
            self.b = {"repo": "o/r", "pr": 12, "base": base, "head_sha": SHA, "head_ref": head_ref}

        def pr_binding(self, pr):
            return dict(self.b, pr=pr)

    def drive(self):
        return tlr.VerifyTest.happy_drive(None)

    def test_pass_carries_binding(self):
        r, _, _ = tlr.make(tempfile.mkdtemp(), drive=self.drive(), io=self.IO(head_ref="feat/7-demo"))
        res = r.verify(7)
        self.assertEqual(res["review"], "pass")
        self.assertEqual(res["binding"], {"repo": "o/r", "pr": 12, "base": "agent", "head_sha": SHA})

    def test_wrong_base_returns(self):
        r, d, _ = tlr.make(tempfile.mkdtemp(), drive=self.drive(), io=self.IO(base="main"))
        res = r.verify(7)
        self.assertNotEqual(res.get("review"), "pass")
        self.assertIn("base", res["feedback"])

    def test_wrong_head_branch_returns(self):
        r, d, _ = tlr.make(tempfile.mkdtemp(), drive=self.drive(), io=self.IO(head_ref="feat/7-other"))
        res = r.verify(7)
        self.assertNotEqual(res.get("review"), "pass")


ONLY_MERGE = {"allow_merge_commit": True, "allow_squash_merge": False, "allow_rebase_merge": False}
PR_RULE = {"type": "pull_request", "parameters": {"allowed_merge_methods": ["merge"]}}
MQ_RULE = {"type": "merge_queue", "parameters": {"merge_method": "MERGE"}}
QNAME = "agent 走 merge queue（merge commit）"


def queue_rows(rules):
    def gh(args):
        if args == ["api", "repos/o/r"]:
            return 0, json.dumps(ONLY_MERGE), ""
        if args == ["api", "repos/o/r/rules/branches/agent"]:
            return 0, json.dumps(rules), ""
        return 1, "", "Branch not protected"
    rows = []
    preflight.check_merge_policy(lambda *r: rows.append(r), {"repo": "o/r", "base": "agent"}, gh)
    return {r[1]: r for r in rows}


class PreflightQueueTest(unittest.TestCase):
    BASE = [{"type": "non_fast_forward"}]

    def test_queue_with_merge_commit_passes(self):
        self.assertTrue(queue_rows(self.BASE + [PR_RULE, MQ_RULE])[QNAME][0])

    def test_missing_queue_fails(self):
        r = queue_rows(self.BASE + [PR_RULE])[QNAME]
        self.assertFalse(r[0])
        self.assertIn("merge_queue", r[2])

    def test_queue_squash_fails(self):
        rules = self.BASE + [PR_RULE, {"type": "merge_queue", "parameters": {"merge_method": "SQUASH"}}]
        self.assertFalse(queue_rows(rules)[QNAME][0])

    def test_pull_request_allowing_squash_fails(self):
        rules = self.BASE + [{"type": "pull_request", "parameters": {"allowed_merge_methods": ["merge", "squash"]}}, MQ_RULE]
        self.assertFalse(queue_rows(rules)[QNAME][0])


if __name__ == "__main__":
    unittest.main()
