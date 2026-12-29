import unittest

import _paths  # noqa: F401
import decisions
import lead
import lead_io
import lead_run
from test_lead_run import GOOD_BODY, finding, make, ok
from test_red_by_tester_chain import CHAIN, RecordsIO, chain_drive, names, val
from test_stale_verdict import SPEC_FAIL, SPEC_FAIL2


DECISION = "允許再一輪修正，請寫測試的 tester 先補紅燈，再由 builder 修正邊界。保留原來的驗收條件。"
BUILDER = "i7-codex-builder"
CAP_FAIL = finding("spec", checks=[dict(SPEC_FAIL2["checks"][0], needs_decision="acceptance",
                                        reason="新程式碼還有問題，需要變更 Test seams 並修改驗收標準"),
                                   *SPEC_FAIL2["checks"][1:]])


class CapIO(RecordsIO):
    gh_user = "lead-acct"
    verify = lead_io.LeadIO.verify
    fix = lead_io.LeadIO.fix

    def __init__(self):
        super().__init__()
        self.head = "a" * 40
        self.held = set()

    def pr_state(self, issue):
        return {"number": 12, "state": "OPEN", "headRefOid": self.head, "headRefName": self.branch}

    def pr_binding(self, pr):
        return {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": self.head, "head_ref": self.branch}

    def issue_url(self, issue):
        return "https://example.test/o/r/issues/7"

    def issue_comments(self, issue):
        return [record["body"] for record in self.records]

    def comment(self, issue, body):
        self.records.append({"author": self.gh_user, "body": body})
        return super().comment(issue, body)

    def labels(self, issue):
        return list(self.held)

    def has_label(self, issue, label):
        return label in self.held

    def add_label(self, issue, label):
        self.held.add(label)

    def remove_label(self, issue, label):
        self.held.discard(label)


class CapScenario(unittest.TestCase):
    def run_lead(self, push=None, gate=False):
        io = self.io
        drive = chain_drive()
        drive.on("review-spec", ok(CAP_FAIL if io.records else SPEC_FAIL), ok(CAP_FAIL))

        def dispatch(argv):
            response = drive(argv)
            if val(argv, "--name") == BUILDER and push and (io.records or len(drive.tasks[BUILDER]) == 2):
                io.head = push
                if gate:
                    io.snap = dict(io.snap, body=GOOD_BODY.replace("Closes #7", ""))
            return response

        runner, _, _ = make(self.tmp, drive=dispatch, io=io, resolved=CHAIN, patch_id_fn=lambda: io.head)
        runner.bind(io)
        result = lead.run_issue(7, io, max_failures=1)
        self.assertEqual(result["status"], "blocked", result)
        return drive

    def stop_at_cap(self, gate=False):
        self.tmp = _paths.tmpdir()
        self.io = CapIO()
        self.run_lead(push="b" * 40, gate=gate)
        report = self.io.records[-1]["body"]
        self.assertIn("超過上限", report)
        self.assertIn("閘門未通過" if gate else "新程式碼還有問題", report)

    def reach_cap(self, gate=False):
        self.stop_at_cap(gate)
        self.io.comment(7, decisions.coordinator_comment("return", "#714", DECISION, "2026-12-20"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, DECISION))


class CapDecisionTest(CapScenario):
    def test_decision_dispatches_red_then_fix_before_reviewing_new_head(self):
        self.reach_cap()
        drive = self.run_lead(push="c" * 40)
        order = names(drive)
        self.assertIn(BUILDER, order)
        writers = order[:order.index(BUILDER)]
        self.assertEqual(len(writers), 2)
        for name in writers:
            self.assertIn("test-writer", name)
        for name in writers + [BUILDER]:
            task = drive.tasks[name][0]
            self.assertIn(DECISION, task)
            self.assertIn("新程式碼還有問題", task)
        reviews = [name for name in order if "review-spec" in name]
        self.assertEqual(len(reviews), 1)
        self.assertIn("c" * 12, drive.tasks[reviews[0]][0])
