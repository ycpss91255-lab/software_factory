import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import coordinator  # noqa: E402


class Run:
    def __init__(self, agent_rc=124):
        self.agent_rc, self.calls = agent_rc, []

    def __call__(self, cmd):
        self.calls.append(list(cmd))
        if "agent" in cmd and "list" in cmd:
            if self.agent_rc:
                return self.agent_rc, "逾時（120 秒）：herdr"
            return 0, json.dumps({"result": {"agents": []}})
        if "tab" in cmd and "list" in cmd:
            return 0, json.dumps({"result": {"tabs": [{"tab_id": "w1:t7", "label": "w1 i7"}]}})
        return 0, ""

    def closes(self):
        return [c for c in self.calls if "close" in c]


class CloseIssueResourcesListFailureTest(unittest.TestCase):
    def test_agent_list_failure_closes_no_tab_and_is_reported(self):
        run = Run(agent_rc=124)
        with self.assertRaises(Exception):
            coordinator.close_issue_resources(7, run)
        self.assertEqual(run.closes(), [])

    def test_close_verified_reports_unconfirmed_instead_of_closing_blindly(self):
        run = Run(agent_rc=124)
        res = coordinator.close_verified(7, run)
        self.assertEqual(run.closes(), [])
        self.assertTrue(any("無法確認" in x for x in res["residual"]))

    def test_successful_listing_still_closes_the_owned_tab(self):
        run = Run(agent_rc=0)
        coordinator.close_issue_resources(7, run)
        self.assertEqual([c[-3:] for c in run.closes()], [["tab", "close", "w1:t7"]])


if __name__ == "__main__":
    unittest.main()
