import json
import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_agy_screen import SCREEN
from test_approvals import CLAUDE_READ_SCREEN, CODEX_SCREEN, CTX, CWD, FakeHerdr

COMMAND = "git status"
AGY_SCREEN = SCREEN.format(command=COMMAND)


class ChangingPane(FakeHerdr):
    def __init__(self, first, later):
        super().__init__(first)
        self.later = later

    def __call__(self, *args):
        result = super().__call__(*args)
        if args[:2] == ("pane", "read"):
            self.screen = self.later
        return result


class AgyPromptGuardTest(unittest.TestCase):
    def check(self, kind, pane, action, keys):
        audit = Path(_paths.tmpdir()) / "audit.jsonl"
        result = approvals.handle(policy.load(), "builder", kind, "i7-codex-builder",
                                  CTX, CWD, pane, str(audit))
        self.assertEqual((result["action"], pane.keys()), (action, keys))
        self.assertEqual([json.loads(line)["action"] for line in audit.read_text().splitlines()], [action])

    def test_prompt_of_another_cli_never_gets_keys(self):
        read = CLAUDE_READ_SCREEN.format(path=f"{CWD}/a.py")
        codex = CODEX_SCREEN.format(cmd=COMMAND)
        for kind, screen, key in (("claude", read, "4"), ("codex", codex, "y"), ("agy", AGY_SCREEN, "1")):
            with self.subTest(matching=kind):
                self.check(kind, FakeHerdr(screen), "approved", [("p9", key)])
        for kind, screen in (("agy", read), ("agy", codex), ("claude", AGY_SCREEN), ("codex", AGY_SCREEN)):
            with self.subTest(kind=kind, screen=screen):
                self.check(kind, FakeHerdr(screen), "escalate", [])

    def test_prompt_replaced_before_reply_never_gets_keys(self):
        for command in (COMMAND, "git push origin agent"):
            for later in (SCREEN.format(command="sudo ls"), ""):
                with self.subTest(command=command, later=later):
                    pane = ChangingPane(SCREEN.format(command=command), later)
                    self.check("agy", pane, "escalate", [])


if __name__ == "__main__":
    unittest.main()
