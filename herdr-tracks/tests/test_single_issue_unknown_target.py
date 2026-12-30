import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, verdict


class UnknownTargetTest(unittest.TestCase):
    def test_write_refused_even_with_single_issue_body(self):
        for args in ('-X PATCH "repos/o/r/pulls/$PR" -f "body=Closes #7"',
                     '"$endpoint" -f "body=Closes #7"',
                     '-X PUT "repos/o/r/$rest"'):
            for agy in (False, True):
                with self.subTest(agy=agy, args=args), tempfile.TemporaryDirectory() as cwd:
                    denied, reason = verdict(TOKEN + "gh api " + args, cwd, agy)
                    self.assertTrue(denied, reason)
                    self.assertIn("lead", reason.lower())
