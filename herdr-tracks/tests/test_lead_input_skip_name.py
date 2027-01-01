import unittest

import _paths  # noqa: F401
from test_lead_input_expected import ASSERTION, SOURCE, adjust


class SkipNamedHelper(unittest.TestCase):
    def test_added_assertion_using_skip_named_helper_is_allowed(self):
        before = SOURCE + "\n    def skip_basis(self):\n        return []\n"
        added = ASSERTION + "        self.assertEqual(self.skip_basis(), [])\n"
        allowed, failed, _ = adjust(self, before, before.replace(ASSERTION, added))
        self.assertIs(allowed, True, failed)


if __name__ == "__main__":
    unittest.main()
