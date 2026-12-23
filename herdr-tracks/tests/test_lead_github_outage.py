import subprocess

import _paths
import test_lead_merge_wait
from test_approve_in_process import ApprovalCase


class OutageScreens(test_lead_merge_wait.MergeScreens):
    def run(self, argv, **kw):
        if self.offline and argv[0] == "gh" and argv[1] != "auth":
            return subprocess.CompletedProcess(argv, 1, "", "network timeout")
        return super().run(argv, **kw)


class GithubOutageTest(ApprovalCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.screen = OutageScreens()
        self.outages = [1]

    def wait(self, seconds):
        if self.screen.offline:
            self.screen.waits.append(seconds)
            self.assertLessEqual(len(self.screen.waits), 100, self.screen.waits[:5])
            self.outages[0] -= 1
            if not self.outages[0]:
                self.outages.pop(0)
                self.screen.offline = False
        super().wait(seconds)

    def test_resume_merge_after_full_outage(self):
        self.completed(self.tmp)
        self.assertEqual(self.screen.waits, [60])
        self.assertEqual(self.screen.attempts, 2)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])
