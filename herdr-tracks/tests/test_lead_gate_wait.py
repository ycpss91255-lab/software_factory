import threading
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase, OtherTeamCase
from test_merge_stale_base import QueryScreens


class GateHeld(BaseException):
    pass


class OtherTeam(OtherTeamCase):
    def gate_free(self, repo):
        self.repo = repo
        self.screen = QueryScreens()
        self.screen.failures = {}
        self.blocked_polls = 0
        try:
            self.completed(_paths.tmpdir())
        except GateHeld:
            self.assertEqual(self.screen.final_calls, 0)
            return False
        return True

    def wait(self, seconds):
        self.blocked_polls += 1
        if self.blocked_polls > 5:
            raise GateHeld
        threading.Event().wait(0.2)


class GateWaitTest(ApprovalCase):
    def wait(self, seconds):
        if self.screen.failed:
            self.screen.waits.append(seconds)
            if seconds == 60 and len(self.screen.waits) == 1:
                self.free_while_waiting = OtherTeam().gate_free(self.repo)
        super().wait(seconds)

    def test_outage_after_final_review_holds_gate_until_limit(self):
        self.free_while_waiting = None
        self.screen = QueryScreens()
        self.screen.failures = {"reviewed pr": 62}
        tmp = _paths.tmpdir()
        self.repo = f"o/r-{Path(tmp).name}"
        rc, result = self.cli(tmp)
        self.assertEqual(self.screen.waits, [60] * 61)
        self.assertIs(self.free_while_waiting, False)
        self.assertEqual(rc, 3, result)
        self.assertIn("needs-coordinator", result["report"])
        self.assertEqual(self.screen.final_calls, 1)
        self.assertEqual(self.screen.repeated, [])
        self.assertEqual(self.screen.attempts, 0)
        self.assertEqual(self.screen.events, [])
        self.assertTrue(OtherTeam().gate_free(self.repo))
