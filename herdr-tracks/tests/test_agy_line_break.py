import json
import unittest
from pathlib import Path
from unittest import mock

import _paths
import approvals
import policy
from test_agy_prompt import PROMPT, ReflowPane
from test_agy_screen import SCREEN
from test_approvals import CTX, CWD

LONG = "git status -- " + "a" * 180


class AgyLineBreakTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(approvals, "_sleep", lambda seconds: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def check_escalates(self, command, wide_command):
        for template in (PROMPT, SCREEN):
            with self.subTest(command=command, legacy=template == PROMPT):
                pane = ReflowPane(template, command, wide_command)
                audit = Path(_paths.tmpdir()) / "audit.jsonl"
                result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                          CTX, CWD, pane, str(audit))
                self.assertEqual((result["action"], pane.keys()), ("escalate", []))
                entry, = map(json.loads, audit.read_text().splitlines())
                self.assertEqual((entry["action"], entry["type"]), ("escalate", "command"))

    def test_break_remains_after_widening(self):
        for first in ("git status", LONG):
            self.check_escalates(first + "\n   sudo ls", first + "\n   sudo ls")

    def test_only_some_breaks_disappear_after_widening(self):
        self.check_escalates(LONG + "\nfile.txt\n   sudo ls", LONG + " file.txt\n   sudo ls")


if __name__ == "__main__":
    unittest.main()
