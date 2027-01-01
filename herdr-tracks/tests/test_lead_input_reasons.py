import unittest

import _paths  # noqa: F401
from test_lead_input_expected import ASSERTION, FILE, SOURCE, adjust


class RejectionReasons(unittest.TestCase):
    def test_unreadable_structure_and_changed_result_are_reported_separately(self):
        reasons = {}
        for name, after in (
            ("structure", SOURCE + "\n    test_extra = None\n"),
            ("result", SOURCE.replace(ASSERTION, "        getattr(self, 'skipTest')('x')\n" + ASSERTION)),
        ):
            allowed, failed, head = adjust(self, SOURCE, after)
            self.assertIs(allowed, False)
            self.assertIn(head[:7], failed)
            reasons[name] = failed.replace(head, "")
        self.assertNotEqual(reasons["structure"], reasons["result"])
        for failed in reasons.values():
            self.assertIn(FILE, failed)
        self.assertIn("test_add", reasons["result"])


if __name__ == "__main__":
    unittest.main()
