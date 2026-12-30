from pathlib import Path
import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict

CREATE = TOKEN + "gh pr create --title demo --body-file "
MERGE = TOKEN + "gh pr merge 12 --merge"


class ShellFormsTest(unittest.TestCase):
    def check(self, command, denied):
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            Path(cwd, "one.md").write_text("Closes #7\n")
            Path(cwd, "two.md").write_text("Closes #7\nCloses #8\n")
            for agy in (False, True):
                with self.subTest(agy=agy, command=command):
                    got, reason = verdict(command, cwd, agy, pull([7], ("demo", "")))
                    self.assertEqual(got, denied, reason)

    def test_wrapped_commands_refused(self):
        for command in (f"for n in 12 13; do {TOKEN}gh pr merge $n --merge; done",
                        f"if true; then {CREATE}two.md; fi",
                        f'url="$({CREATE}two.md)"',
                        f'echo "$({MERGE})"',
                        f"({MERGE})"):
            self.check(command, True)

    def test_allowed_commands_continue(self):
        for command in (f'url="$({CREATE}one.md)"', f"if true; then {CREATE}one.md; fi", "echo 'gh pr merge 12 --merge'"):
            self.check(command, False)
