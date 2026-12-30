import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, verdict


class UnrelatedApiTest(unittest.TestCase):
    def test_variables_outside_pr_writes_continue(self):
        for args in ("api graphql -f query='query($n: Int!) { viewer { login } }' -F \"n=$n\"",
                     'api -X POST "repos/$repo/issues/$n/comments" -f "body=$text"',
                     'pr comment 12 --body "$text"'):
            for agy in (False, True):
                with self.subTest(agy=agy, args=args), tempfile.TemporaryDirectory() as cwd:
                    denied, reason = verdict(TOKEN + "gh " + args, cwd, agy)
                    self.assertFalse(denied, reason)
