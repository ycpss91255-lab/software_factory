import json
import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_agy_screen import SCREEN
from test_approvals import CTX, CWD, FakeHerdr

WIDTH = 60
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


if __name__ == "__main__":
    unittest.main()
