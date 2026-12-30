import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict


class RoleTest(unittest.TestCase):
    def test_only_lead_can_merge_valid_pr(self):
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            for role, denied in (("coordinator", True), ("admin", False)):
                with self.subTest(role=role):
                    got, reason = verdict(TOKEN + "gh pr merge 12 --merge", cwd, reply=pull([7]),
                                          HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                                          HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_REPO="o/r")
                    self.assertEqual(got, denied, reason)
                    if denied:
                        self.assertIn("僅由該 issue 的 lead 流程合併", reason)
