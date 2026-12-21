import unittest

import _paths  # noqa: F401
import test_coordinator_watch as base
from test_coordinator_stuck import APPROVAL


class WatchResolveTest(unittest.TestCase):
    setUp = base.WatchTest.setUp
    poll = base.WatchTest.poll

    def test_escalation_stops_repeating_once_resolved(self):
        url = "https://example.invalid/o/r/issues/7#issuecomment-9"
        self.assertEqual(self.poll(100), "")
        self.report = {"kind": "needs-coordinator", "handoff_url": url}
        self.assertIn(url, self.poll(101))
        self.report = None
        self.assertEqual(self.poll(3701), "")
        self.assertEqual(self.poll(7301), "")

    def test_approval_prompt_repeats_while_unresolved(self):
        self.herdr.screens["i7-codex-builder"] = APPROVAL
        self.poll(100)
        self.herdr.screens["i7-claude-lead"] += "step two\n"
        self.assertIn("核准提示", self.poll(3700))
        self.herdr.screens["i7-claude-lead"] += "step three\n"
        self.assertIn("核准提示", self.poll(7300))


if __name__ == "__main__":
    unittest.main()
