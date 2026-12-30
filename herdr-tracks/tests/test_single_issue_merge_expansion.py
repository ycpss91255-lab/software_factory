import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict


class MergeExpansionTest(unittest.TestCase):
    def test_unverified_merge(self):
        for args in ('$number', '"$(printf 12)"', '12 --body "$extra"', '12 --subject "$(printf %s "$extra")"'):
            with self.subTest(args=args), tempfile.TemporaryDirectory() as cwd:
                fake_gh(cwd)
                command = TOKEN + "gh pr merge " + args + " --merge"
                denied, reason = verdict(command, cwd, reply=pull([7]), HERDR_TRACKS_AGENT="1", number="12", extra="Fixes #8",
                                         HERDR_TRACKS_ROLE="admin", HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_REPO="o/r")
                self.assertTrue(denied, reason)
