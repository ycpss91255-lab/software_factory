from functools import partial
from unittest.mock import patch

import _paths
import resources
from test_approve_in_process import ApprovalCase, Screens
from test_swap_admission import sample


class SwapRolesTest(ApprovalCase):
    def setUp(self):
        self.screen = Screens({})
        self.events = []
        self.free = 173
        self.elapsed = 0
        drive = self.screen.drive

        def record(argv):
            role = argv[argv.index("--name") + 1].split("-", 2)[2]
            if role != "builder":
                self.events.append(role)
                self.free = 173
            return drive(argv)

        self.screen.drive = record
        self.enterContext(patch("resources.local_sample", self.probe))
        timed = partial(resources.wait_until_admit, sleep=self.sleep, clock=lambda: self.elapsed)
        self.enterContext(patch("resources.wait_until_admit", timed))

    def probe(self, cfg):
        self.events.append(self.free)
        return dict(sample(4096, self.free), cpu_busy_pct=99, recommended_parallel=0)

    def sleep(self, seconds):
        self.assertGreater(seconds, 0)
        self.elapsed += seconds
        self.events.append("wait")
        self.free = 820

    def test_each_role_waits_for_swap_before_start(self):
        self.completed(_paths.tmpdir())
        roles = ("review-spec", "review-standards", "tester", "review-final")
        self.assertCountEqual([e for e in self.events if e in roles], roles)
        for role in roles:
            index = self.events.index(role)
            self.assertEqual(self.events[max(0, index - 3):index], [173, "wait", 820], self.events)
