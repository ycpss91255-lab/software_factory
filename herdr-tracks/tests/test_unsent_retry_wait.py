import os
import unittest

from test_state_before_submit import PILOT_STATE_HASH
from test_unsent_task import ClaudeDrive


class ClearedThenWorkingDrive(ClaudeDrive):
    def __init__(self):
        super().__init__()
        self.lagging = ["idle", "idle"]

    def status(self, name):
        if "enter" in self.keys:
            if self.lagging:
                return self.lagging.pop()
            self.activity = "working"
        return super().status(name)

    def herdr(self, *a, check=True):
        result = super().herdr(*a, check=check)
        if a[1:2] == ("send-keys",) and "enter" in a[3:]:
            self.draft = ""
        return result


class UnsentRetryWaitTest(unittest.TestCase):
    def test_cleared_draft_waits_for_status_to_catch_up(self):
        d = ClearedThenWorkingDrive()
        code, data = d.run("claude")
        self.assertEqual((code, data["status"], data.get("agent_status")), (5, "running", "working"))
        self.assertEqual((d.state()["hash"], d.keys.count("enter"), len(d.prompts)), (d.new, 1, 1))

    def test_done_agent_still_unsent_restores_state_and_rerun_dispatches(self):
        for prior in (None, PILOT_STATE_HASH):
            with self.subTest(prior=prior):
                d = ClaudeDrive()
                d.activity = "done"
                if prior:
                    d.prior(prior)
                before = d.state() if prior else None
                code, data = d.run("claude")
                self.assertEqual((code, data["status"]), (4, "failed"))
                after = d.state() if os.path.exists(d.state_path) else None
                d.reply = None
                code, data = d.run("claude")
                self.assertEqual((after, code, data.get("agent_status"), len(d.prompts)), (before, 5, "working", 2))
                self.assertEqual(d.state()["hash"], d.new)


if __name__ == "__main__":
    unittest.main()
