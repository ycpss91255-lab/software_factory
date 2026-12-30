import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict

ADMIN = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ROLE": "admin", "HERDR_TRACKS_ISSUE": "7", "HERDR_TRACKS_REPO": "o/r"}


class MergeSubjectTest(unittest.TestCase):
    def test_subject_checked_for_every_flag_form(self):
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            for flag in ("--subject ", "--subject=", "-t "):
                for subject, denied in (('"Fixes #8"', True), ('"$extra"', True),
                                        ('"Fixes #7"', False), ("demo", False)):
                    with self.subTest(flag=flag, subject=subject):
                        command = f"{TOKEN}gh pr merge 12 --merge {flag}{subject}"
                        got, reason = verdict(command, cwd, reply=pull([7]), extra="Fixes #8", **ADMIN)
                        self.assertEqual(got, denied, reason)
                        if denied:
                            self.assertIn("每個 issue 各開一個 PR", reason)
