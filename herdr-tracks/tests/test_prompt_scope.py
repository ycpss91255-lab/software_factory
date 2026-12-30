import unittest

import _paths
import approval_prompt
import approvals
import policy
from test_agy_prompt import PROMPT
from test_approvals import CLAUDE_READ_SCREEN, CLAUDE_TRUST_SCREEN, CODEX_SCREEN, CTX, CWD, FakeHerdr


def handle(screen, kind="codex"):
    pane = FakeHerdr(screen)
    result = approvals.handle(policy.load(), "builder", kind, "i7-codex-builder", CTX, CWD, pane, None)
    return result["action"], pane.keys()


class PromptScopeTest(unittest.TestCase):
    def test_conflicting_prompts_never_send_keys(self):
        question = "Would you like to run the following command?\n"
        trust = question + CLAUDE_TRUST_SCREEN
        self.assertEqual(approval_prompt.parse_prompt(trust)["type"], "trust")
        self.assertEqual(handle(trust, "claude"), ("escalate", []))
        screen = question + "Would you like to make the following edits?\n" + (
            "  $ git add docs/a.md\n› 1. Yes, proceed (y)\n  2. No (esc)\n"
        )
        self.assertEqual(handle(screen), ("escalate", []))

    def test_codex_after_agy_quote(self):
        prefix = "Requesting permission for:\nRun this command?\n\n"
        screen = CODEX_SCREEN.format(cmd="git add docs/a.md")
        self.assertEqual(handle(prefix + screen), ("approved", [("p9", "y")]))

    def test_quoted_trust_in_output(self):
        command = "git add docs/a.md"
        screen = CODEX_SCREEN.format(cmd=command).replace("`x`", "`git add`")
        for prefix in ("", "    12 +Quick safety check: Is this a project you created or one you trust?\n\n",
                       "    13 +❯ 1. Yes, I trust this folder\n", 'question = "Quick safety check"\n'):
            with self.subTest(prefix=prefix):
                parsed = approval_prompt.parse_prompt(prefix + screen)
                self.assertEqual(parsed["type"], "command")
                self.assertEqual(parsed["command"], command)
                self.assertEqual(handle(prefix + screen), ("approved", [("p9", "y")]))

    def test_quoted_trust_across_prompt_types(self):
        prefix = 'label = "Yes, I trust this folder"\n\n'
        for screen, key, value in (
            (PROMPT.format(command="git status"), "command", "git status"),
            (CLAUDE_READ_SCREEN.format(path="/etc/hostname"), "path", "/etc/hostname"),
            ("Would you like to make the following edits?\nDestination: docs/a.md\n› 1. Yes\n",
             "paths", ["docs/a.md"]),
        ):
            with self.subTest(key=key):
                current = approval_prompt.parse_prompt(screen)
                self.assertEqual(current[key], value)
                self.assertEqual(approval_prompt.parse_prompt(prefix + screen), current)

    def test_quoted_trust_in_command(self):
        command = "git grep 'Yes, I trust this folder'"
        for screen in (CODEX_SCREEN.format(cmd=command), PROMPT.format(command=command)):
            with self.subTest(screen=screen):
                parsed = approval_prompt.parse_prompt(screen)
                self.assertEqual(parsed["type"], "command")
                self.assertEqual(parsed["command"], command)
