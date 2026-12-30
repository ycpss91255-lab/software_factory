import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, verdict


class EndpointTest(unittest.TestCase):
    def test_unknown_write_target(self):
        for command in ('endpoint=repos/o/r/pulls/12/merge; ' + TOKEN + 'gh api -X PUT "$endpoint"',
                        TOKEN + 'gh api -X PUT "repos/o/r/pulls/$(printf 12)/merge"',
                        TOKEN + 'gh api -X POST "$endpoint" -f "body=Closes #7"'):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as cwd:
                denied, reason = verdict(command, cwd)
                self.assertTrue(denied, reason)
                self.assertIn("lead", reason.lower())

    def test_reads_and_issue_writes(self):
        for command in ('gh api "$endpoint"', 'gh api -X GET "$endpoint" -f page=1',
                        'gh api -X POST "repos/$repo/issues/7/comments" -f body=demo'):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as cwd:
                denied, reason = verdict(TOKEN + command, cwd)
                self.assertFalse(denied, reason)
