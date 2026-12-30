import json
import unittest

import _paths  # noqa: F401
import lead
import lead_run
from test_lead_run import make
from test_lead_run_sync_limit import BehindIO
from test_red_by_tester_chain import CHAIN, chain_drive, val

CAUSE = "交派後 agent 沒有開始動作"
FAILED = (4, {"status": "failed", "error": CAUSE, "screen": ""})


class LeadStartFailureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.io = BehindIO()
        self.io.conflicts = 0
        self.drive = chain_drive()
        self.drive.on("tester", FAILED)

    def run_team(self, resolved=CHAIN):
        runner, _, _ = make(self.tmp, drive=self.drive, io=self.io, resolved=resolved,
                            patch_id_fn=lambda: self.io.head)
        runner.bind(self.io)
        return lead.run_issue(7, self.io, max_failures=1)

    def assert_local(self, result):
        self.assertNotEqual(lead_run.exit_code(result["status"]), 0)
        self.assertNotIn("needs-coordinator", self.io.held)
        self.assertNotIn("決策請求", "".join(self.io.issue_comments(7)))
        self.assertNotIn("session_message", result)

    def test_start_failure_stops_for_lead(self):
        result = self.run_team()
        self.assert_local(result)
        detail = json.dumps(result, ensure_ascii=False)
        self.assertIn("tester", detail)
        self.assertIn(CAUSE, detail)
        self.assertRegex(detail, "重跑|重試|重新啟動|retry")
        self.assertRegex(detail, "換|切替|switch|vendor")
