import json
import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_agy_screen import SCREEN
from test_approvals import CTX, CWD, FakeHerdr

WIDTH = 68
NARROW = SCREEN.replace("─" * 202, "─" * WIDTH)


class AgyFixedWidthTest(unittest.TestCase):
    def check_screen(self, screen, action, keys, target=None):
        pane = FakeHerdr(screen)
        audit = Path(_paths.tmpdir()) / "audit.jsonl"
        result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                  CTX, CWD, pane, str(audit))
        self.assertEqual((result["action"], pane.keys()), (action, keys))
        entry, = map(json.loads, audit.read_text().splitlines())
        self.assertEqual((entry["action"], entry["type"]), (action, "command"))
        if target is not None:
            self.assertEqual(entry["target"], target)

    def test_wrapped_command_is_approved_when_pane_cannot_be_widened(self):
        first = "python3 -I -m unittest discover -s herdr-tracks/tests -p"
        last = "test_agy_prompt.py -v"
        self.check_screen(NARROW.format(command=f"{first}\n{last}"), "approved", [("p9", "1")], f"{first} {last}")

    def test_line_filling_narrow_pane_is_not_joined(self):
        first = "git status "
        for command in (first + "a" * (WIDTH - 3 - len(first)) + "\nb.txt",
                        "git status -s\n" + "a" * WIDTH + "\nb.txt"):
            with self.subTest(command=command):
                self.check_screen(NARROW.format(command=command), "escalate", [])

    def test_wide_character_with_one_column_left_requires_escalation(self):
        first = "git status ".ljust(WIDTH - 3 - 1, "a")
        self.check_screen(NARROW.format(command=f"{first}\n文.txt"), "escalate", [])

    def test_continuation_that_would_have_fit_is_still_approved(self):
        for left, last in ((1, "b.txt"), (2, "文.txt")):
            with self.subTest(left=left, last=last):
                first = "git status ".ljust(WIDTH - 3 - left, "a")
                self.check_screen(NARROW.format(command=f"{first}\n{last}"), "approved", [("p9", "1")], f"{first} {last}")

    def test_wrapped_header_text_requires_escalation(self):
        first = "git status -- " + "a" * 48
        for header in ("Command", "Requesting permission for:", "Run this command?"):
            with self.subTest(header=header):
                self.check_screen(NARROW.format(command=f"{first}\n{header}"), "escalate", [])

    def test_scrolled_command_text_forming_prompt_headers_requires_escalation(self):
        first = "git push origin agent ".ljust(WIDTH - 5, "a")
        for middle in ("   Reason: ".ljust(WIDTH - 2, "b"), "─" * WIDTH, "Reason:".ljust(WIDTH - 2, "b")):
            with self.subTest(middle=middle):
                command = f"{first}\nCommand\n{middle}\nRequesting permission for:\n   git status"
                screen = NARROW.format(command=command).split(first + "\n", 1)[1]
                self.check_screen(screen, "escalate", [])

    def test_partly_indented_line_is_not_joined(self):
        for indent in (" ", "  "):
            with self.subTest(indent=len(indent)):
                self.check_screen(NARROW.format(command=f"git status\n{indent}-s"), "escalate", [])

    def test_two_allowed_commands_are_not_approved_together(self):
        for command in ("git status", "git diff --stat"):
            self.check_screen(NARROW.format(command=command), "approved", [("p9", "1")], command)
        self.check_screen(NARROW.format(command="git status\n   git diff --stat"), "escalate", [])


if __name__ == "__main__":
    unittest.main()
