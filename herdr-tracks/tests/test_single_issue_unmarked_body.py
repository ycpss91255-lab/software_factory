from pathlib import Path
import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, verdict


class UnmarkedBodyTest(unittest.TestCase):
    def test_batch_pr_refused(self):
        with tempfile.TemporaryDirectory() as cwd:
            Path(cwd, "two.md").write_text("Closes #7\nCloses #8\n")
            for command in ("gh pr create --title demo --body-file two.md",
                            "gh api -X POST repos/o/r/pulls -f 'body=Closes #7 Closes #8'"):
                for agy in (False, True):
                    with self.subTest(agy=agy, command=command):
                        got, reason = verdict(TOKEN + command, cwd, agy)
                        self.assertTrue(got)
                        self.assertRegex(reason, r"(?i)issue.*PR|PR.*issue")

    def test_api_edit_with_variable_pr_number(self):
        path = '"repos/o/r/pulls/$PR"'
        with tempfile.TemporaryDirectory() as cwd:
            for args, denied in ((f"-X PATCH {path} -f 'body=Closes #7 Closes #8'", True),
                                 (f"-X PATCH {path} -f 'body=Closes #7'", False),
                                 (path, False)):
                for agy in (False, True):
                    with self.subTest(agy=agy, args=args):
                        got, reason = verdict(f"PR=12; {TOKEN}gh api {args}", cwd, agy)
                        self.assertEqual(got, denied, reason)
                        if denied:
                            self.assertRegex(reason, r"(?i)issue.*PR|PR.*issue")
