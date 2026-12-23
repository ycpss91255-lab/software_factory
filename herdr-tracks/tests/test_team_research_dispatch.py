import unittest

import _paths  # noqa: F401
from test_lead_run import GOOD_ISSUE
from test_red_by_tester_chain import names, val
from test_team_fills_sections import EXAMPLE, ROOT, SEAM, verify


class ResearchDispatchTest(unittest.TestCase):
    def test_researcher_uses_own_account_and_slot(self):
        _, drive, _ = verify(GOOD_ISSUE + ROOT, EXAMPLE)
        calls = [call for call in drive.calls if "research" in val(call, "--name")]
        self.assertTrue(calls, "未派研究員")
        self.assertEqual(val(calls[0], "--gh-user"), "res-acct")
        self.assertEqual(val(calls[0], "--role"), "researcher")
        self.assertIn("--research", calls[0])


if __name__ == "__main__":
    unittest.main()
