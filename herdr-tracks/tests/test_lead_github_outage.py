import json
import subprocess
from pathlib import Path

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

    def test_queue_escalation_when_every_call_fails(self):
        self.outages = [1000]
        rc, result = self.cli(self.tmp)
        self.assertEqual(rc, 3, result)
        self.assertEqual(self.screen.waits, [60] * 61)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])
        self.assertIn("network timeout", json.dumps(result, ensure_ascii=False))
        folder = Path(self.tmp, "box", "outbox")
        rows = [json.loads(path.read_text()) for path in sorted(folder.rglob("*.json"))]
        actions = [(row["action"], row["body"]) for row in rows if row["issue"] == 7]
        label = actions.index(("add", "needs-coordinator"))
        self.assertTrue(any(kind == "issue" and "network timeout" in body
                            for kind, body in actions[:label]), actions)

    def test_restart_limit_after_work_resumes(self):
        self.outages = [40, 40]
        self.screen.offline = True
        self.completed(self.tmp)
        self.assertEqual(self.screen.waits, [60] * 80)
        self.assertEqual(self.screen.attempts, 2)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])
