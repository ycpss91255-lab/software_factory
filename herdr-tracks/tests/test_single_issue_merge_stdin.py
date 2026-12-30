from pathlib import Path
import tempfile
import unittest
from unittest import mock

import single_issue_hook
from single_issue_hook import TOKEN, fake_gh, pull, verdict

ENTRY = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"


class MergeStdinTest(unittest.TestCase):
    def test_lead_rest_merge_requires_verifiable_message(self):
        merge = TOKEN + "gh api -X PUT repos/o/r/pulls/12/merge "
        with tempfile.TemporaryDirectory() as cwd, mock.patch.object(single_issue_hook, "HOOK", ENTRY):
            fake_gh(cwd)
            for args, denied in (
                ("--input -", True),
                ("-F commit_message=@-", True),
                ("-F 'commit_message=Fixes #8'", True),
                ("-F 'commit_message=Fixes #7'", False),
            ):
                with self.subTest(args=args):
                    got, reason = verdict(
                        merge + args, cwd, reply=pull([7]), HERDR_TRACKS_AGENT="1",
                        HERDR_TRACKS_ROLE="admin", HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_REPO="o/r",
                    )
                    self.assertEqual(got, denied, reason)
