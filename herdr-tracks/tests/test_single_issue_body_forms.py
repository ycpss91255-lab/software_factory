from pathlib import Path
import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, verdict

CLAUDE = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ISSUE": "7"}
CODEX = {**CLAUDE, "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_REPO": "o/r"}


class BodyFormsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = tmp.name
        Path(self.cwd, "one.md").write_text("Closes #7\n")
        Path(self.cwd, "two.md").write_text("Closes #7\nCloses #8\n")

    def check(self, args, denied, marks):
        with self.subTest(args=args, role=marks.get("HERDR_TRACKS_ROLE")):
            got, reason = verdict(TOKEN + "gh pr " + args, self.cwd, **marks)
            self.assertEqual(got, denied, reason)

    def test_file_flags(self):
        for marks in (CLAUDE, CODEX):
            for flag in ("-F ", "--body-file="):
                self.check(f"create --title demo {flag}two.md", True, marks)
                self.check(f"create --title demo {flag}one.md", False, marks)

    def test_inline_flags(self):
        for flag in ("--body ", "--body=", "-b "):
            self.check(f"create --title demo {flag}'Closes #7, closes #8'", True, CLAUDE)
            self.check(f"create --title demo {flag}'Closes #7'", False, CLAUDE)

    def test_unknown_body(self):
        for args in ("create --fill", "create --title demo", "create --title demo --body-file -"):
            self.check(args, True, CLAUDE)

    def test_edit_without_body(self):
        for args in ("edit 12 --base agent", "edit 12 --add-label bug"):
            self.check(args, False, CLAUDE)
