import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import single_issue_hook
from single_issue_hook import TOKEN, fake_gh, pull, verdict

ENTRY = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"
ADMIN = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ROLE": "admin", "HERDR_TRACKS_ISSUE": "7", "HERDR_TRACKS_REPO": "o/r"}


class MergeSourceTest(unittest.TestCase):
    def test_message_outside_command_text_cannot_close_another_issue(self):
        with tempfile.TemporaryDirectory() as cwd, mock.patch.object(single_issue_hook, "HOOK", ENTRY):
            fake_gh(cwd)
            Path(cwd, "message.txt").write_text("Fixes #8\n")
            Path(cwd, "merge.json").write_text(json.dumps({"commit_message": "Fixes #8"}))
            for args in ("--input merge.json", "-F commit_message=@message.txt", "-F commit_title=@-", "--input -"):
                for agy in (False, True):
                    with self.subTest(agy=agy, args=args):
                        command = f"{TOKEN}gh api -X PUT repos/o/r/pulls/12/merge {args}"
                        denied, reason = verdict(command, cwd, agy, pull([7]), **ADMIN)
                        self.assertTrue(denied, reason)
                        self.assertIn("每個 issue 各開一個 PR", reason)
