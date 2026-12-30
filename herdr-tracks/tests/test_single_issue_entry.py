from pathlib import Path
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import single_issue_hook
from single_issue_hook import TOKEN, fake_gh, pull, verdict

ENTRY = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"


class EntryTest(unittest.TestCase):
    def test_registered_entry_applies_single_issue_rule(self):
        with tempfile.TemporaryDirectory() as cwd, mock.patch.object(single_issue_hook, "HOOK", ENTRY):
            fake_gh(cwd)
            Path(cwd, "one.md").write_text("Closes #7\n")
            Path(cwd, "two.md").write_text("Closes #7\nCloses #8\n")
            for command, denied in (("gh pr create --title demo --body-file two.md", True),
                                    ("gh api -X POST repos/o/r/pulls -f 'body=Closes #7 Closes #8'", True),
                                    ("gh pr merge 12 --merge", True),
                                    ("gh pr create --title demo --body-file one.md", False)):
                for agy in (False, True):
                    for marks in ({}, {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ISSUE": "7"}):
                        with self.subTest(agy=agy, command=command, marks=marks):
                            got, reason = verdict(TOKEN + command, cwd, agy, pull([7]), **marks)
                            self.assertEqual(got, denied, reason)
                            if denied:
                                self.assertIn("每個 issue 各開一個 PR", reason)
