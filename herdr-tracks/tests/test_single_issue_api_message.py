from pathlib import Path
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import single_issue_hook
from single_issue_hook import TOKEN, fake_gh, pull, verdict

ENTRY = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"
ADMIN = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ROLE": "admin", "HERDR_TRACKS_ISSUE": "7", "HERDR_TRACKS_REPO": "o/r"}


class ApiMessageTest(unittest.TestCase):
    def test_lead_merge_message_must_be_literal(self):
        with tempfile.TemporaryDirectory() as cwd, mock.patch.object(single_issue_hook, "HOOK", ENTRY):
            fake_gh(cwd)
            for field, denied in (('"commit_message=$extra"', True), ('"commit_title=$(printf %s "$extra")"', True),
                                  ('"commit_message=Fixes #8"', True), ('"commit_message=Fixes #7"', False)):
                for agy in (False, True):
                    with self.subTest(agy=agy, field=field):
                        command = TOKEN + "gh api -X PUT repos/o/r/pulls/12/merge -f " + field
                        got, reason = verdict(command, cwd, agy, pull([7]), extra="Fixes #8", **ADMIN)
                        self.assertEqual(got, denied, reason)
