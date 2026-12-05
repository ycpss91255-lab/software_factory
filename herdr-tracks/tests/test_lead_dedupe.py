"""同一 issue 重複 blocked 時不重複留言與加標籤（#218）：上報留言依 task_hash 去重，標籤已存在不重加。
全部以假 io、假 gh 測試。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import handoff  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
from test_lead import BAD, FakeIO  # noqa: E402
from test_lead_io import FakeRun, mk  # noqa: E402


class DedupeIO(FakeIO):
    """記得先前貼過的留言與標籤；has_comment／has_label 是 lead 去重用的查詢。"""

    def __init__(self, results, hashes=(), labels=(), fail_query=False):
        super().__init__(results)
        self.hashes, self.labels, self.fail_query = set(hashes), set(labels), fail_query

    def has_comment(self, issue, task_hash):
        if self.fail_query:
            raise lead_io.GhError("query failed")
        return task_hash in self.hashes

    def has_label(self, issue, label):
        if self.fail_query:
            raise lead_io.GhError("query failed")
        return label in self.labels

    def comment(self, issue, body):
        b = handoff.parse(body)
        if b:
            self.hashes.add(b["task_hash"])
        return super().comment(issue, body)

    def add_label(self, issue, label):
        self.labels.add(label)
        return super().add_label(issue, label)


def blocked_run(io):
    return lead.run_issue(7, io, max_failures=0)


class EscalationDedupeTest(unittest.TestCase):
    def test_escalation_comment_carries_a_task_hash(self):
        io = DedupeIO([BAD])
        blocked_run(io)
        b = handoff.parse(io.comments[-1])
        self.assertTrue(b["task_hash"])
        self.assertEqual(handoff.validate(b), [])

    def test_same_blocker_twice_comments_and_labels_once(self):
        io = DedupeIO([BAD, BAD])
        blocked_run(io)
        blocked_run(io)
        self.assertEqual(len(io.comments), 1)
        self.assertEqual(io.log.count(("label", "needs-coordinator")), 1)

    def test_reruns_never_message_the_coordinator(self):
        io = DedupeIO([BAD, BAD])
        blocked_run(io)
        r = blocked_run(io)
        self.assertEqual(r["status"], "blocked")
        self.assertFalse([x for x in io.log if isinstance(x, tuple) and x[0] == "notify"])   # lead 不回傳 coordinator（#371）

    def test_a_different_blocker_still_gets_its_own_comment(self):
        io = DedupeIO([BAD, dict(BAD, feedback="另一個問題")])
        blocked_run(io)
        blocked_run(io)
        self.assertEqual(len(io.comments), 2)
        self.assertEqual(io.log.count(("label", "needs-coordinator")), 1)

    def test_label_already_on_the_issue_is_not_added_again(self):
        io = DedupeIO([BAD], labels={"needs-coordinator"})
        blocked_run(io)
        self.assertNotIn(("label", "needs-coordinator"), io.log)
        self.assertEqual(len(io.comments), 1)

    def test_query_failure_falls_back_to_commenting(self):
        io = DedupeIO([BAD], fail_query=True)
        r = blocked_run(io)
        self.assertEqual(r["status"], "blocked")
        self.assertEqual(len(io.comments), 1)
        self.assertIn(("label", "needs-coordinator"), io.log)
        self.assertNotIn("incomplete", r)

    def test_io_without_the_queries_behaves_as_before(self):
        io = FakeIO([BAD, BAD])
        blocked_run(io)
        blocked_run(io)
        self.assertEqual(len(io.comments), 2)


class LeadIOQueriesTest(unittest.TestCase):
    def comment_with(self, status, task_hash):
        block = {"phase": "report", "role": lead.ROLE, "issue": 7, "pr": None, "head_sha": "", "status": status,
                 "decisions": [], "blockers": ["x"], "next": "等待排除阻礙", "task_hash": task_hash}
        return handoff.render("決策請求", block)

    def test_has_comment_finds_the_same_hash(self):
        run = FakeRun()
        run.on("gh", "issue", "view", out=json.dumps(["閒聊", self.comment_with("blocked", "esc-abc")]))
        io, _ = mk(run)
        self.assertTrue(io.has_comment(7, "esc-abc"))

    def test_has_comment_ignores_other_hashes(self):
        run = FakeRun()
        run.on("gh", "issue", "view", out=json.dumps([self.comment_with("blocked", "esc-other")]))
        io, _ = mk(run)
        self.assertFalse(io.has_comment(7, "esc-abc"))

    def test_has_comment_is_false_without_comments(self):
        run = FakeRun()
        run.on("gh", "issue", "view", out="[]")
        io, _ = mk(run)
        self.assertFalse(io.has_comment(7, "esc-abc"))

    def test_has_label_reads_the_issue_labels(self):
        run = FakeRun()
        run.on("gh", "issue", "view", out=json.dumps(["bug", "needs-decision"]))
        io, _ = mk(run)
        self.assertTrue(io.has_label(7, "needs-decision"))
        self.assertFalse(io.has_label(7, "other"))
        cmd = [c for c in run.cmds() if c[:3] == ["gh", "issue", "view"]][0]
        self.assertIn("labels", cmd)


if __name__ == "__main__":
    unittest.main()
