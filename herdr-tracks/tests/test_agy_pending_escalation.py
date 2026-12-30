import json
import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_agy_pending_options import SCREENS
from test_approvals import CTX, CWD, FakeHerdr


class PendingEscalationTest(unittest.TestCase):
    def test_pending_options_escalate_without_keys(self):
        for state, screen in SCREENS.items():
            with self.subTest(state=state):
                pane = FakeHerdr(screen)
                audit = Path(_paths.tmpdir()) / "audit.jsonl"
                result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                          CTX, CWD, pane, str(audit))
                self.assertEqual((result["action"], pane.keys()), ("escalate", []))
                self.assertEqual([json.loads(line)["action"] for line in audit.read_text().splitlines()],
                                 ["escalate"])
