import json
import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_agy_prompt import REASON, ReflowPane
from test_approvals import CTX, CWD, FakeHerdr

SCREEN = f"""Command
{'─' * 202}

Requesting permission for:
   {{command}}

Run this command?
> 1. Yes, run command
  2. Yes, and always allow in this conversation for commands that start with '…'
  3. Yes, and always allow for commands that start with '…' (Persist to settings.json)
  4. No, cancel

  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command
"""
WITH_REASON = SCREEN.replace("Requesting", f"Reason: {REASON}\n\nRequesting")


class AgyScreenTest(unittest.TestCase):
    def check_screen(self, pane, action, keys, target=None):
        audit = Path(_paths.tmpdir()) / "audit.jsonl"
        result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                  CTX, CWD, pane, str(audit))
        self.assertEqual((result["action"], pane.keys()), (action, keys))
        entry, = map(json.loads, audit.read_text().splitlines())
        self.assertEqual(entry["action"], action)
        if target is not None:
            self.assertEqual(entry["target"], target)
        return result

    def test_allow(self):
        command = "python3 -I -m unittest discover -s herdr-tracks/tests -p test_agy_prompt.py -v"
        self.check_screen(FakeHerdr(SCREEN.format(command=command)), "approved", [("p9", "1")], command)

    def test_cancel(self):
        command = "git push origin agent"
        self.check_screen(FakeHerdr(WITH_REASON.format(command=command)), "rejected", [("p9", "esc")], command)

    def test_escalation_reason(self):
        for template, reason in ((SCREEN, ""), (WITH_REASON, REASON)):
            with self.subTest(reason=reason):
                pane = FakeHerdr(template.format(command="sudo ls"))
                result = self.check_screen(pane, "escalate", [], "sudo ls")
                self.assertEqual((result["reason"], result["pane"]), (reason, "p9"))

    def test_padding_around_command(self):
        pane = FakeHerdr(SCREEN.format(command="\n   git status\n"))
        self.check_screen(pane, "approved", [("p9", "1")], "git status")

    def test_incomplete(self):
        for screen in (SCREEN.format(command="git status\n\nsudo ls"),
                       SCREEN.format(command="git status …"),
                       SCREEN.format(command="git status ..."),
                       SCREEN.format(command="git status").replace("4. No, cancel", "")):
            with self.subTest(screen=screen):
                self.check_screen(FakeHerdr(screen), "escalate", [])

    def test_two_indented_commands(self):
        pane = FakeHerdr(SCREEN.format(command="git status\n   curl -sI https://example.com"))
        self.check_screen(pane, "escalate", [])

    def test_full_width_word_split(self):
        first = "git status -- " + "a" * 185
        pane = ReflowPane(SCREEN, first + "\nb.txt", first + "b.txt")
        self.check_screen(pane, "escalate", [])

    def test_three_lines_still_wrapped_in_wide_pane(self):
        tests = "herdr-tracks/tests"
        first = "python3 -I -m unittest discover -s"
        last = f"{tests} -p test_agy_prompt.py"
        command = f"{first}\n{tests} -t\n{last}"
        pane = ReflowPane(SCREEN, command, f"{first} {tests} -t\n{last}")
        self.check_screen(pane, "approved", [("p9", "1")], f"{first} {tests} -t {last}")

    def test_scrolled_prompt_with_indented_headers(self):
        command = "git push origin agent\n   Command\n   Requesting permission for:\n   git status"
        screen = SCREEN.format(command=command).split("git push origin agent\n", 1)[1]
        self.check_screen(FakeHerdr(screen), "escalate", [])

    def test_each_header_requires_column_one(self):
        for header in ("Command", "Requesting permission for:", "Run this command?"):
            with self.subTest(header=header):
                screen = SCREEN.format(command="git status").replace(header, "   " + header)
                self.check_screen(FakeHerdr(screen), "escalate", [])

    def test_missing_first_indent(self):
        screen = SCREEN.replace("   {command}", "{command}")
        self.check_screen(FakeHerdr(screen.format(command="git status")), "escalate", [])

    def test_confirmed_wrap(self):
        first = "git status -- " + "a" * 180
        command = first + "\nfile.txt"
        self.check_screen(ReflowPane(SCREEN, command), "approved", [("p9", "1")])
