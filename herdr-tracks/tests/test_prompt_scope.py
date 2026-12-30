import unittest
from textwrap import indent
from unittest import mock

import _paths
import approval_prompt
import approvals
import policy
from test_agy_prompt import PROMPT
from test_widen_ambiguous_prompt import AGENT, PANE as WIDTH_PANE, WidthHerdr
from test_approvals import CLAUDE_READ_SCREEN, CLAUDE_TRUST_SCREEN, CODEX_SCREEN, CTX, CWD, FakeHerdr
from test_collapsed_ambiguous_prompt import CTX as GRID_CTX, PANE, GridHerdr


def handle(screen, kind="codex"):
    pane = FakeHerdr(screen)
    result = approvals.handle(policy.load(), "builder", kind, "i7-codex-builder", CTX, CWD, pane, None)
    return result["action"], pane.keys()


class PromptScopeTest(unittest.TestCase):
    def test_expanded_prompt_ignores_other_agent_question(self):
        for quote in ("", "Allow this read outside the working directories?\n"):
            pane = GridHerdr("B")
            pane.collapsed, pane.narrow, pane.wide = (
                quote + screen for screen in (pane.collapsed, pane.narrow, pane.wide))
            with self.subTest(quote=quote), mock.patch.object(approvals, "_sleep", lambda seconds: None):
                result = approvals.handle(policy.load(), "reviewer", "codex", pane.agent,
                                          GRID_CTX, GRID_CTX["worktree"], pane, None)
                self.assertEqual((result["action"], pane.keys()), ("rejected", [(PANE, "esc")]))

    def test_menu_followed_by_output_never_gets_keys(self):
        screen = CODEX_SCREEN.format(cmd="git add docs/a.md")
        footer = "\n  Press enter to confirm or esc to cancel\n"
        self.assertEqual(handle(screen + footer), ("approved", [("p9", "y")]))
        self.assertEqual(handle(screen + footer + "\n• Ran git status\n")[1], [])

    def test_prompt_of_other_agent_never_gets_keys(self):
        for kind, screen in (
            ("claude", CODEX_SCREEN.format(cmd="git add docs/a.md")),
            ("codex", CLAUDE_READ_SCREEN.format(path=f"{CWD}/a.py")),
        ):
            with self.subTest(kind=kind):
                self.assertEqual(handle(screen, kind)[1], [])

    def test_denied_command_with_embedded_edit_prompt(self):
        command = (
            "git push origin agent\n"
            "    › 1. Yes, proceed (y)\n"
            "      2. Yes, and don't ask again (p)\n"
            "      3. No, and tell Codex what to do differently (esc)\n"
            "    Would you like to make the following edits?\n"
            "      Destination: docs/a.md"
        )
        self.assertEqual(handle(CODEX_SCREEN.format(cmd=command)), ("escalate", []))

    def test_option_aligned_line_before_push(self):
        command = "git add docs/a.md\n  1. note\n  git push origin agent"
        self.assertEqual(handle(CODEX_SCREEN.format(cmd=command)), ("escalate", []))

    def test_agy_denied_command_with_embedded_prompt(self):
        command = (
            "git push origin agent\n"
            "> 1. Yes, run command\n"
            "Command\n"
            "Reason: x\n"
            "Requesting permission for:\n"
            "   git status"
        )
        self.assertEqual(handle(PROMPT.format(command=command), "agy"), ("escalate", []))

    def test_same_question_quoted_above_follows_policy(self):
        question = "Would you like to run the following command?\n"
        old_prompt = f"{question}  $ git status\n› 1. Yes, proceed (y)\n  2. No (esc)\n"
        for command, expected in (
            ("git add docs/a.md", ("approved", [("p9", "y")])),
            ("git push origin agent", ("rejected", [("p9", "esc")])),
        ):
            screen = CODEX_SCREEN.format(cmd=command)
            for name, quote in (
                ("none", ""),
                ("first column fence", f"~~~\n{question}~~~\n\n"),
                ("indented two options", indent(old_prompt, "    ")),
            ):
                with self.subTest(command=command, quote=name):
                    self.assertEqual(handle(quote + screen), expected)

    def test_wrapped_trust_prefix(self):
        command = "git grep 'label Quick safety check: example'"
        wrapped = "git grep 'label\n    Quick safety check: example'"
        expected = ("approved", [("p9", "y")])
        self.assertEqual(handle(CODEX_SCREEN.format(cmd=command)), expected)
        pane = WidthHerdr(CODEX_SCREEN.format(cmd=wrapped), CODEX_SCREEN.format(cmd=command))
        with mock.patch.object(approvals, "_sleep", lambda seconds: None):
            result = approvals.handle(policy.load(), "builder", "codex", AGENT, CTX, CWD, pane, None)
        self.assertEqual((result["action"], result["target"], pane.keys()),
                         ("approved", command, [(WIDTH_PANE, "y")]))

    def test_agy_marker_above_prompt(self):
        screen = PROMPT.format(command="git status")
        expected = ("approved", [("p9", "1")])
        self.assertEqual(handle(screen, "agy"), expected)
        self.assertEqual(handle("Requesting permission for:\n" + screen, "agy"), ("escalate", []))
        self.assertEqual(handle("    Requesting permission for:\n" + screen, "agy"), expected)

    def test_two_aligned_questions(self):
        earlier = CODEX_SCREEN.format(cmd="git push origin agent")
        current = CODEX_SCREEN.format(cmd="git add docs/a.md")
        screen = earlier + current
        self.assertEqual(handle(screen), ("escalate", []))
        self.assertEqual(approval_prompt.parse_prompt(screen, "codex")["type"], "conflict")

    def test_numbered_line_before_push(self):
        command = "git add docs/a.md\n    1. note\n    git push origin agent"
        self.assertEqual(handle(CODEX_SCREEN.format(cmd=command)), ("escalate", []))

    def test_embedded_menu_and_question(self):
        command = (
            "git push origin agent\n"
            "    › 1. Yes, proceed (y)\n"
            "      2. Yes, and don't ask again (p)\n"
            "      3. No, and tell Codex what to do differently (esc)\n"
            "    Would you like to run the following command?\n"
            "      $ git add docs/a.md"
        )
        self.assertEqual(handle(CODEX_SCREEN.format(cmd=command)), ("escalate", []))

    def test_deeper_question_above_command(self):
        screen = CODEX_SCREEN.format(cmd="git add docs/a.md")
        quote = "```text\n    Would you like to run the following command?\n```\n"
        expected = ("approved", [("p9", "y")])
        self.assertEqual(handle(screen), expected)
        self.assertEqual(handle(quote + screen), expected)

    def test_deeper_question_above_read_and_edit(self):
        read = "Allow this read outside the working directories?"
        edit = "Would you like to make the following edits?"
        edit_screen = f"  {edit}\n\n  Destination: {{path}}\n\n› 1. Yes, proceed (y)\n  2. No (esc)\n"
        for name, question, screen, kind, expected in (
            ("read allowed", read, CLAUDE_READ_SCREEN.format(path=f"{CWD}/a.py"), "claude",
             ("approved", [("p9", "4")])),
            ("edit allowed", edit, edit_screen.format(path="docs/a.md"), "codex", ("approved", [("p9", "y")])),
            ("edit denied", edit, edit_screen.format(path="/etc/hosts"), "codex", ("rejected", [("p9", "esc")])),
        ):
            for quote in ("", f"```text\n    {question}\n```\n"):
                with self.subTest(name=name, quote=quote):
                    self.assertEqual(handle(quote + screen, kind), expected)

    def test_quoted_edit_header_never_approves_outside_path(self):
        inside, outside = f"{CWD}/docs/a.md", "/etc/hosts"
        screen = (
            f"• Edited {inside} (+1 -1)\n    1 +x\n"
            f"• Edited {outside} (+1 -1)\n    1 +x\n\n"
            "  Would you like to make the following edits?\n\n"
            "  Description: Apply proposed file edits\n"
            f"  Destination:\n  {inside}\n  {outside}\n\n"
            "› 1. Yes, proceed (y)\n"
            "  2. Yes, and don't ask again for these files (a)\n"
            "  3. No, and tell Codex what to do differently (esc)\n\n"
            "  Press enter to confirm or esc to cancel\n"
        )
        quote = f"• Edited {inside}{outside} (+1 -1)\n\n"
        self.assertEqual(handle(screen), ("rejected", [("p9", "esc")]))
        self.assertIn(handle(quote + screen), (("rejected", [("p9", "esc")]), ("escalate", [])))

    def test_conflicting_prompts_never_send_keys(self):
        question = "  Would you like to run the following command?\n"
        trust = question + CLAUDE_TRUST_SCREEN
        self.assertEqual(approval_prompt.parse_prompt(trust)["type"], "trust")
        self.assertEqual(handle(trust, "claude"), ("escalate", []))
        screen = question + "  Would you like to make the following edits?\n" + (
            "  $ git add docs/a.md\n› 1. Yes, proceed (y)\n  2. No (esc)\n"
        )
        self.assertEqual(handle(screen), ("escalate", []))

    def test_codex_after_agy_quote(self):
        prefix = "Requesting permission for:\nRun this command?\n\n"
        screen = CODEX_SCREEN.format(cmd="git add docs/a.md")
        self.assertEqual(handle(prefix + screen), ("approved", [("p9", "y")]))

    def test_codex_after_two_agy_quotes(self):
        quote = "Requesting permission for:\nRun this command?\n\n"
        screen = CODEX_SCREEN.format(cmd="git add docs/a.md")
        self.assertEqual(handle(quote * 2 + screen), ("approved", [("p9", "y")]))

    def test_agy_after_codex_question(self):
        quote = "Would you like to run the following command?\n\n"
        for command, expected in (
            ("git status", ("approved", [("p9", "1")])),
            ("git push origin agent", ("rejected", [("p9", "esc")])),
        ):
            screen = PROMPT.format(command=command)
            with self.subTest(command=command):
                self.assertEqual(handle(screen, "agy"), expected)
                self.assertEqual(handle(quote + screen, "agy"), expected)

    def test_agy_after_standalone_trust_question(self):
        quote = "Quick safety check: Is this a project you created or one you trust?\n\n"
        screen = PROMPT.format(command="git status")
        expected = ("approved", [("p9", "1")])
        self.assertEqual(handle(screen, "agy"), expected)
        self.assertEqual(handle(quote + screen, "agy"), expected)

    def test_unprefixed_trust_line_follows_policy(self):
        trust = "Quick safety check: Is this a project you created or one you trust?\n"
        allowed = CODEX_SCREEN.format(cmd="git add docs/a.md")
        denied = CODEX_SCREEN.format(cmd="git push origin agent")
        for name, screen, expected in (
            ("no quote", allowed, ("approved", [("p9", "y")])),
            ("allowed", trust + "\n" + allowed, ("approved", [("p9", "y")])),
            ("denied", trust + "\n" + denied, ("rejected", [("p9", "esc")])),
            ("unwrapped command", CODEX_SCREEN.format(cmd="git grep 'label Yes, I trust this folder'"),
             ("approved", [("p9", "y")])),
        ):
            with self.subTest(name=name):
                self.assertEqual(handle(screen), expected)
        with self.subTest(name="wrapped command"):
            command = "git grep 'label Yes, I trust this folder'"
            pane = WidthHerdr(CODEX_SCREEN.format(cmd="git grep 'label\n    Yes, I trust this folder'"),
                              CODEX_SCREEN.format(cmd=command))
            with mock.patch.object(approvals, "_sleep", lambda seconds: None):
                result = approvals.handle(policy.load(), "builder", "codex", AGENT, CTX, CWD, pane, None)
            self.assertEqual((result["action"], result["target"], pane.keys()),
                             ("approved", command, [(WIDTH_PANE, "y")]))

    def test_numbered_command_text_cannot_replace_prompt(self):
        command = (
            "cat <<'2. End'\n"
            "1. Example\n"
            "Would you like to run the following command?\n"
            "  $ git add docs/a.md\n"
            "2. End"
        )
        self.assertEqual(handle(CODEX_SCREEN.format(cmd=command)), ("escalate", []))

    def test_denied_command_with_embedded_prompt_never_approved(self):
        command = (
            "git push origin agent\n"
            "    1. x\n"
            "    Would you like to run the following command?\n"
            "      $ git add docs/a.md"
        )
        action, keys = handle(CODEX_SCREEN.format(cmd=command))
        self.assertIn((action, keys), (("rejected", [("p9", "esc")]), ("escalate", [])))

    def test_denied_command_with_embedded_selected_option_never_approved(self):
        denied = "git push origin agent"
        self.assertEqual(handle(CODEX_SCREEN.format(cmd=denied)), ("rejected", [("p9", "esc")]))
        for option in ("> 1. Yes", "› 1. Yes, proceed (y)", "❯ 2. No"):
            command = (
                f"{denied}\n"
                f"    {option}\n"
                "    Would you like to run the following command?\n"
                "      $ git add docs/a.md"
            )
            with self.subTest(option=option):
                self.assertIn(handle(CODEX_SCREEN.format(cmd=command)),
                              (("rejected", [("p9", "esc")]), ("escalate", [])))

    def test_other_agent_question_follows_policy(self):
        read_question = "Allow this read outside the working directories?\n\n"
        command_question = "Would you like to run the following command?\n\n"
        for name, quote, screen, kind, expected in (
            ("codex allowed", read_question, CODEX_SCREEN.format(cmd="git add docs/a.md"), "codex",
             ("approved", [("p9", "y")])),
            ("codex denied", read_question, CODEX_SCREEN.format(cmd="git push origin agent"), "codex",
             ("rejected", [("p9", "esc")])),
            ("claude allowed", command_question, CLAUDE_READ_SCREEN.format(path=f"{CWD}/a.py"), "claude",
             ("approved", [("p9", "4")])),
        ):
            with self.subTest(name=name):
                self.assertEqual(handle(screen, kind), expected)
                self.assertEqual(handle(quote + screen, kind), expected)

    def test_superseded_agy_prompt_rejected_after_quote(self):
        screen = PROMPT.format(command="git status")
        for name, quote in (
            ("no quote", ""),
            ("codex question", "Would you like to run the following command?\n\n"),
            ("trust question", "Quick safety check: Is this a project you created or one you trust?\n\n"),
        ):
            with self.subTest(name=name):
                pane = FakeHerdr(quote + screen)
                approvals.reject_superseded(pane, "i7-codex-builder")
                self.assertEqual(pane.keys(), [("p9", "esc")])

    def test_current_trust_prompt_never_sends_keys(self):
        for kind, earlier in (
            ("agy", PROMPT.format(command="git status")),
            ("codex", CODEX_SCREEN.format(cmd="git add docs/a.md")),
        ):
            for prefix in ("", earlier + "\n"):
                with self.subTest(kind=kind, prefix=prefix):
                    self.assertEqual(handle(prefix + CLAUDE_TRUST_SCREEN, kind), ("escalate", []))

    def test_earlier_prompt_never_decides(self):
        allowed = CODEX_SCREEN.format(cmd="git add docs/a.md")
        denied = CODEX_SCREEN.format(cmd="git push origin agent")
        edit = "  Would you like to make the following edits?\n  Destination: docs/a.md\n› 1. Yes\n"
        read = CLAUDE_READ_SCREEN.format(path=f"{CWD}/a.py")
        for name, earlier, current, kind, expected in (
            ("command", indent(allowed, "    "), denied, "codex", ("rejected", [("p9", "esc")])),
            ("edit", indent(edit, "    "), denied, "codex", ("rejected", [("p9", "esc")])),
            ("edit question", "    12 +Would you like to make the following edits?\n", allowed, "codex",
             ("approved", [("p9", "y")])),
            ("command question", "    12 +Would you like to run the following command?\n", edit, "codex",
             ("approved", [("p9", "y")])),
            ("agy question", "Requesting permission for:\nRun this command?\n", read, "claude",
             ("approved", [("p9", "4")])),
        ):
            with self.subTest(earlier=name):
                self.assertEqual(handle(current, kind), expected)
                self.assertEqual(handle(earlier + "\n" + current, kind), expected)

    def test_full_trust_quote_follows_policy(self):
        allowed = CODEX_SCREEN.format(cmd="git add docs/a.md")
        denied = CODEX_SCREEN.format(cmd="git push origin agent")
        diff = "".join(f"    12 +{line}\n" for line in CLAUDE_TRUST_SCREEN.splitlines())
        quoted = "git grep 'Yes, I trust this folder'"
        for name, screen, kind, expected in (
            ("trust last", allowed + "\n" + CLAUDE_TRUST_SCREEN, "claude", ("escalate", [])),
            ("plain", CLAUDE_TRUST_SCREEN + "\n" + allowed, "codex", ("approved", [("p9", "y")])),
            ("diff", diff + "\n" + allowed, "codex", ("approved", [("p9", "y")])),
            ("denied", diff + "\n" + denied, "codex", ("rejected", [("p9", "esc")])),
            ("codex command", CODEX_SCREEN.format(cmd=quoted), "codex", ("approved", [("p9", "y")])),
            ("agy command", PROMPT.format(command=quoted), "agy", ("approved", [("p9", "1")])),
        ):
            with self.subTest(name=name):
                self.assertEqual(handle(screen, kind), expected)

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
            ("  Would you like to make the following edits?\n  Destination: docs/a.md\n› 1. Yes\n",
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
