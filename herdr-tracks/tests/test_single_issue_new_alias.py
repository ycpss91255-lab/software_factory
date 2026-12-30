from pathlib import Path
import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, verdict


class NewAliasTest(unittest.TestCase):
    def test_new_checks_body_like_create(self):
        with tempfile.TemporaryDirectory() as cwd:
            Path(cwd, "one.md").write_text("Closes #7\n")
            Path(cwd, "two.md").write_text("Closes #7\nCloses #8\n")
            for args, denied in (("--body-file two.md", True), ("--fill", True), ("--body-file one.md", False)):
                for agy in (False, True):
                    with self.subTest(agy=agy, args=args):
                        got, reason = verdict(f"{TOKEN}gh pr new --title demo {args}", cwd, agy)
                        self.assertEqual(got, denied, reason)
