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


class AgyEmbeddedHeaderTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(approvals, "_sleep", lambda seconds: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_command_contains_whole_prompt_header(self):
        for template in (PROMPT, SCREEN):
            for indent in ("", "   "):
                with self.subTest(legacy=template == PROMPT, indent=len(indent)):
                    header = template[:template.index("   {command}")]
                    command = f"sudo ls\n{header}{indent}git status"
                    pane = ReflowPane(template, command, command)
                    audit = Path(_paths.tmpdir()) / "audit.jsonl"
                    result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                              CTX, CWD, pane, str(audit))
                    self.assertEqual((result["action"], pane.keys()), ("escalate", []))
                    entry, = map(json.loads, audit.read_text().splitlines())
                    self.assertEqual((entry["action"], entry["type"]), ("escalate", "command"))


if __name__ == "__main__":
    unittest.main()
