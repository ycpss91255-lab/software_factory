import json
import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_agy_prompt import PROMPT
from test_approvals import CTX, CWD, FakeHerdr

LINES = ["sudo ls"] + [f"{CWD}/dir{n} {CWD}/file{n}" for n in range(4)]


class AgyEscalationCommandTest(unittest.TestCase):
    def test_long_command_is_reported_in_full(self):
        pane = FakeHerdr(PROMPT.format(command="\n".join(LINES)))
        audit = Path(_paths.tmpdir()) / "audit.jsonl"
        result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                  CTX, CWD, pane, str(audit))
        self.assertIn(" ".join(LINES), json.dumps(result, ensure_ascii=False))
        self.assertEqual((result["action"], pane.keys()), ("escalate", []))


if __name__ == "__main__":
    unittest.main()
