import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401
from single_issue_hook import TOKEN, verdict


class ExpansionTest(unittest.TestCase):
    def test_dynamic_body(self):
        for prefix in ("gh pr create --body ", "gh pr new --body ", "gh pr edit 12 --body ",
                       "gh api repos/o/r/pulls -f body=", "gh api -X PATCH repos/o/r/pulls/12 -f body="):
            for body in ('"Closes #7 $extra"', '"Closes #7 $(cat extra.md)"'):
                with self.subTest(prefix=prefix, body=body), tempfile.TemporaryDirectory() as cwd:
                    Path(cwd, "extra.md").write_text("Fixes #8")
                    command = "extra='Fixes #8'; " + TOKEN + prefix + body
                    denied, reason = verdict(command, cwd)
                    self.assertTrue(denied, reason)
                    self.assertIn("--body-file", reason)

    def test_literal_body(self):
        for arg in ("--body 'Closes #7 $extra'", "--body-file one.md"):
            with self.subTest(arg=arg), tempfile.TemporaryDirectory() as cwd:
                Path(cwd, "one.md").write_text("Closes #7")
                denied, reason = verdict(TOKEN + "gh pr create " + arg, cwd)
                self.assertFalse(denied, reason)
