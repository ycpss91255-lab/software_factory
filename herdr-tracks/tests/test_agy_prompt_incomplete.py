import json
import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_agy_prompt import PROMPT
from test_approvals import CTX, CWD, FakeHerdr


class AgyIncompleteCommandTest(unittest.TestCase):
    def check_escalates_without_keys(self, screen):
        pane = FakeHerdr(screen)
        audit = Path(_paths.tmpdir()) / "audit.jsonl"
        result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                  CTX, CWD, pane, str(audit))
        self.assertEqual((result["action"], pane.keys()), ("escalate", []))
        entries = [json.loads(line) for line in audit.read_text().splitlines()]
        self.assertEqual([(e["action"], e["type"]) for e in entries], [("escalate", "command")])

    def test_path_split_after_slash(self):
        self.check_escalates_without_keys(PROMPT.format(command=f"cat {CWD}/\nherdr-tracks/a.py"))

    def test_path_split_after_hyphen(self):
        self.check_escalates_without_keys(PROMPT.format(command=f"cat {CWD}/herdr-\ntracks/a.py"))

    def test_command_start_scrolled_off_screen(self):
        full = PROMPT.format(command=f"sudo cat\n{CWD}/a.py")
        self.check_escalates_without_keys(full[full.index(f"{CWD}/a.py"):])


if __name__ == "__main__":
    unittest.main()
