import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict


class UnmarkedMergeTest(unittest.TestCase):
    def check(self, command, denied):
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            for agy in (False, True):
                with self.subTest(agy=agy, command=command):
                    got, reason = verdict(TOKEN + command, cwd, agy, pull([7], ("demo", "Fixes #7")))
                    self.assertEqual(got, denied, reason)
                    if denied:
                        self.assertIn("lead", reason.lower())

    def test_direct_merge_points_to_lead(self):
        self.check("gh pr merge 12 --merge", True)
        self.check("gh api -X PUT repos/o/r/pulls/12/merge", True)

    def test_api_merge_with_variable_pr_number(self):
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            command = 'PR=12; ' + TOKEN + 'gh api -X PUT "repos/o/r/pulls/$PR/merge"'
            for role in (None, "coordinator", "admin"):
                with self.subTest(role=role):
                    marks = dict(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                                 HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_REPO="o/r") if role else {}
                    denied, reason = verdict(
                        command, cwd, reply=pull([7]), **marks,
                    )
                    self.assertTrue(denied, reason)
                    self.assertIn("lead", reason.lower())

    def test_lead_flow_and_reads_continue(self):
        self.check("python3 -I app/use/lead_run.py --config sf.toml --issue 7 --slug demo", False)
        self.check("gh pr view 12", False)
