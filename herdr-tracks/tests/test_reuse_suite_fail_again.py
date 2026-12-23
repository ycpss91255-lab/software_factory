import json
import unittest

import _paths
import lead
import lead_run
from test_lead_run import make
from test_stale_verdict import HEAD_A, HEAD_B
from test_two_stage_review import FINAL_PASS, LeadIO, TWO, called, two_stage


FAILURE = "full-suite 失敗 (exit 1)"
AGAIN = dict(verdict="fixes", summary="新 head 完整測試仍失敗", fixes=[FAILURE], return_reasons=["full_suite"])


class ReuseSuiteFailAgainTest(unittest.TestCase):
    def sync(self, first):
        s = two_stage(final=(first, AGAIN))
        runner, _, _ = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, resolved=TWO,
                            patch_id_fn=lambda: "72d530d0613f")
        rows = {}
        head = HEAD_A
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=head, head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=head)

        def statuses(*args):
            for sha, row in rows.items():
                if any(f"commits/{sha}/statuses" in arg for arg in args):
                    return json.dumps([[row]])
            return "[]"

        def start(name):
            if "review-final" in name:
                record()

        def record():
            failed = head == HEAD_B or first is not FINAL_PASS
            rows[head] = dict(context="full-suite", creator={"login": "fin-acct"},
                              state="failure" if failed else "success",
                              description=f"test --all (exit {int(failed)}) tests=1")
            return int(failed), rows[head]["description"]

        def command(argv, **kw):
            if any(str(arg).endswith("full_suite.py") for arg in argv):
                return record()
            return shell(argv, **kw)

        shell, runner.sh = runner.sh, command
        s.io.gh = statuses
        s.drive.after_start = start
        runner.verify(7)
        head = HEAD_B
        s.io.snap = dict(s.io.snap, head_sha=head)
        before = len(called(s))
        io = LeadIO([])
        io.verify = runner.verify
        io.merge_guard = runner.merge_guard
        code = lead_run.exit_code(lead.run_issue(7, io, max_failures=0)["status"])
        return called(s)[before:], code, io.log

    def test_suite_failing_again_on_new_head_blocks_merge(self):
        failing_first = dict(verdict="fixes", summary="需修正", fixes=[FAILURE], return_reasons=["full_suite"])
        for first in (FINAL_PASS, failing_first):
            with self.subTest(first=first["verdict"]):
                names, code, log = self.sync(first)
                self.assertEqual(names, [], log)
                self.assertNotEqual(code, 0, log)
                self.assertNotIn("merge", log)
