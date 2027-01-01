import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import _paths  # noqa: F401
import approvals
import policy
from test_widen_ambiguous_prompt import AGENT, CTX, WidthHerdr

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "hooks"))
import policy_guard  # noqa: E402


CODEX = """  Would you like to run the following command?

  Reason: 允許唯讀核對狀態嗎？

  $ {}

› 1. Yes, proceed (y)
  2. No, and tell Codex what to do differently (esc)
"""
CLAUDE = """Bash command

   {}

 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""


class MultilineCommandTest(unittest.TestCase):
    def check_command(self, first, second, *, wrapped=False, fixed=False, kind="codex"):
        template, indent = (CODEX, "  ") if kind == "codex" else (CLAUDE, "   ")
        raw = first + (" " if wrapped else "\n") + second
        narrow = template.format(first + "\n" + indent + second)
        screen = WidthHerdr(narrow, template.format(raw) if wrapped else narrow, zoomed=fixed)
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {"HERDR_TRACKS_ROLE": "builder",
                                                                         "HERDR_TRACKS_WORKTREE": cwd}):
            verdict, reason = policy_guard.command_policy(raw, cwd, None)
            self.assertEqual(verdict == "approve", wrapped, reason)
            result = approvals.handle(policy.load(), "builder", kind, AGENT, dict(CTX, worktree=cwd),
                                      cwd, screen, os.path.join(cwd, "audit"))
        keys = [call[-1] for call in screen.keys()]
        if wrapped:
            self.assertEqual((result["action"], result["target"], keys), ("approved", raw, ["y"]))
        else:
            self.assertIn((result["action"], keys), [("rejected", ["esc"]), ("escalate", [])])

    def test_second_command_requires_policy_check(self):
        for second in ("sudo ls", "curl https://example.com"):
            with self.subTest(second=second):
                self.check_command("git status", second)

    def test_unverifiable_break(self):
        self.check_command("git status", "sudo ls", fixed=True)

    def test_full_line_break_and_wrap(self):
        first = "git status -- " + "x" * 44
        for wrapped in (False, True):
            with self.subTest(wrapped=wrapped):
                self.check_command(first, "sudo ls", wrapped=wrapped)

    def test_claude_second_command(self):
        self.check_command("git status", "sudo ls", kind="claude")

    def claude_command(self, narrow, raw, expected):
        screen = WidthHerdr(CLAUDE.format(narrow.replace("\n", "\n   ")), CLAUDE.format(raw.replace("\n", "\n   ")))
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_WORKTREE": cwd}):
            verdict, reason = policy_guard.command_policy(raw, cwd, None)
            self.assertEqual(verdict, expected, reason)
            result = approvals.handle(policy.load(), "builder", "claude", AGENT, dict(CTX, worktree=cwd),
                                      cwd, screen, os.path.join(cwd, "audit"))
        return result, [call[-1] for call in screen.keys()]

    def test_claude_allowed_bash_escalates_without_keys(self):
        first = "git status -- " + "x" * 44
        raw = first + " herdr-tracks/use"
        for narrow in (raw, first + "\nherdr-tracks/use"):
            with self.subTest(narrow=narrow):
                result, keys = self.claude_command(narrow, raw, "approve")
                self.assertEqual((result["action"], keys), ("escalate", []))

    def test_claude_escalation_preserves_confirmed_wrap(self):
        first = "git status -- " + "x" * 44
        raw = first + " herdr-tracks/use"
        result, keys = self.claude_command(first + "\nherdr-tracks/use", raw, "approve")
        self.assertEqual((result["action"], result["target"], keys), ("escalate", raw, []))

    def test_claude_explicit_denial_sends_only_escape(self):
        denied = "git push origin agent"
        multi = "git status\n" + denied
        for narrow, raw in ((denied, denied), ("git push origin\nagent", denied), (multi, multi)):
            with self.subTest(narrow=narrow):
                result, keys = self.claude_command(narrow, raw, "reject")
                self.assertEqual((result["action"], keys), ("rejected", ["esc"]))

    def test_claude_multiline_without_denial_escalates_without_keys(self):
        for raw, expected in (("git status\ngit status", "approve"), ("sudo ls", "escalate"),
                              ("git status\nsudo ls", "escalate")):
            with self.subTest(raw=raw), patch.object(approvals, "_sleep", lambda seconds: None):
                result, keys = self.claude_command(raw, raw, expected)
                self.assertEqual((result["action"], keys), ("escalate", []))

    def test_claude_full_line_break_rejects_denied_second_command(self):
        raw = "git status -- " + "x" * 44 + "\ncurl https://example.com"
        with patch.object(approvals, "_sleep", lambda seconds: None):
            result, keys = self.claude_command(raw, raw, "reject")
        self.assertEqual((result["action"], keys), ("rejected", ["esc"]))

    def test_two_read_only_commands_with_confirmed_break(self):
        raw = "git status\ngit status"
        with self.subTest(source="prompt"), tempfile.TemporaryDirectory() as cwd:
            prompt = CODEX.format(raw.replace("\n", "\n  "))
            screen = WidthHerdr(prompt, prompt)
            result = approvals.handle(policy.load(), "builder", "codex", AGENT, dict(CTX, worktree=cwd),
                                      cwd, screen, os.path.join(cwd, "audit"))
            keys = [call[-1] for call in screen.keys()]
            self.assertEqual((result["action"], keys), ("approved", ["y"]))
        with self.subTest(source="hook"), tempfile.TemporaryDirectory() as cwd:
            env = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_WORKTREE": cwd}
            event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd,
                     "tool_input": {"command": raw}}
            with patch.dict(os.environ, env), patch.object(sys, "stdin", io.StringIO(json.dumps(event))):
                with patch.object(sys, "stdout", io.StringIO()) as out, patch.object(sys, "stderr", io.StringIO()) as err:
                    self.assertEqual(policy_guard.main(), 0, err.getvalue())
            self.assertEqual(out.getvalue(), "")

    def test_two_read_only_commands_with_unverifiable_break(self):
        prompt = CODEX.format("git status\n  git status")
        screen = WidthHerdr(prompt, prompt, zoomed=True)
        with tempfile.TemporaryDirectory() as cwd:
            result = approvals.handle(policy.load(), "builder", "codex", AGENT, dict(CTX, worktree=cwd),
                                      cwd, screen, os.path.join(cwd, "audit"))
        keys = [call[-1] for call in screen.keys()]
        self.assertIn((result["action"], keys), [("rejected", ["esc"]), ("escalate", [])])


class RereadScreenTest(unittest.TestCase):
    def handle(self, narrow, wide, *, expected=False):
        screens = [CODEX.format(text.replace("\n", "\n  ")) for text in (narrow, wide)]
        herdr = WidthHerdr(*screens)
        with tempfile.TemporaryDirectory() as cwd, patch.object(approvals, "_sleep", lambda seconds: None):
            result = approvals.handle(policy.load(), "builder", "codex", AGENT, dict(CTX, worktree=cwd), cwd, herdr,
                                      os.path.join(cwd, "audit"), expected_screen=screens[0] if expected else None)
        return result, [call[-1] for call in herdr.keys()]

    def test_pipefail_line_only_approves_allowed_test_command(self):
        test = "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py | rg x"
        for second in ("rm -rf x", test.replace("-I", "-I -W ignore"), test + " > file", test):
            with self.subTest(second=second):
                prompt = "set -o pipefail\n" + second
                result, keys = self.handle(prompt, prompt)
                if second == test:
                    self.assertEqual((result["action"], keys), ("approved", ["y"]))
                else:
                    self.assertIn((result["action"], keys), [("rejected", ["esc"]), ("escalate", [])])

    def test_pipefail_approves_allowed_test_command_without_widening(self):
        prompt = CODEX.format("set -o pipefail\n  python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py | rg x")
        for layout in ({"zoomed": True}, {"left": None, "right": None}):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as cwd:
                screen = WidthHerdr(prompt, prompt, **layout)
                result = approvals.handle(policy.load(), "builder", "codex", AGENT, dict(CTX, worktree=cwd),
                                          cwd, screen, os.path.join(cwd, "audit"))
                keys = [call[-1] for call in screen.keys()]
                self.assertEqual((result["action"], keys), ("approved", ["y"]))

    def handle_fixed_width(self, command, layout):
        prompt = CODEX.format(command.replace("\n", "\n  "))
        options = dict(layout)
        ratio = options.pop("ratio", None)
        screen = WidthHerdr(prompt, prompt, **options)
        if ratio is not None:
            screen.ratio = ratio
        start = screen.ratio
        with tempfile.TemporaryDirectory() as cwd, patch.object(approvals, "_sleep", lambda seconds: None):
            result = approvals.handle(policy.load(), "builder", "codex", AGENT, dict(CTX, worktree=cwd),
                                      cwd, screen, os.path.join(cwd, "audit"))
        self.assertEqual(screen.ratio, start)
        return result, [call[-1] for call in screen.keys()]

    def test_pipefail_uses_policy_when_resize_keeps_ratio(self):
        test = "set -o pipefail\npython3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py | rg x"
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_WORKTREE": cwd}):
            verdict, reason = policy_guard.command_policy(test + " sudo ls", cwd, None)
            self.assertEqual(verdict, "approve", reason)
            verdict, reason = policy_guard.command_policy(test + "\nsudo ls", cwd, None)
            self.assertNotEqual(verdict, "approve", reason)
        for layout in ({"ratio": 0.05}, {"zoomed": True}, {"left": None, "right": None}):
            with self.subTest(command="uncertain break", layout=layout):
                result, keys = self.handle_fixed_width(test + "\nsudo ls", layout)
                self.assertEqual((result["action"], keys), ("escalate", []))
        with self.subTest(command="confirmed break"):
            result, keys = self.handle_fixed_width(test, {"ratio": 0.05})
            self.assertEqual((result["action"], keys), ("approved", ["y"]))

    def test_pipefail_denied_command_without_widening_sends_escape(self):
        command = "set -o pipefail\ngit push origin agent"
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_WORKTREE": cwd}):
            verdict, reason = policy_guard.command_policy(command, cwd, None)
            self.assertEqual(verdict, "reject", reason)
        for layout in ({"ratio": 0.05}, {"zoomed": True}, {"left": None, "right": None}):
            with self.subTest(layout=layout):
                result, keys = self.handle_fixed_width(command, layout)
                self.assertEqual((result["action"], keys), ("rejected", ["esc"]))

    def test_middle_pipefail_with_conflicting_wraps_escalates_without_keys(self):
        prompt = "git status\nset -o pipefail\ncurl https://example.com"
        result, keys = self.handle(prompt, prompt)
        self.assertEqual((result["action"], keys), ("escalate", []))

    def test_mixed_break_denial_escalates_without_keys(self):
        lines = ["git status",
                 "python3 -I herdr-tracks/use/open_pr.py --config sf.toml --worktree w --title-file t.txt --body-file",
                 "test/long-directory-name/pull-request-body.md --draft"]
        prompt = "\n".join(lines)
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_WORKTREE": cwd}):
            for raw, expected in ((prompt, "approve"), (" ".join(lines), "approve"),
                                  (lines[0] + "\n" + " ".join(lines[1:]), "reject")):
                verdict, reason = policy_guard.command_policy(raw, cwd, None)
                self.assertEqual(verdict, expected, reason)
        result, keys = self.handle(prompt, prompt)
        self.assertEqual((result["action"], keys), ("escalate", []))

    def test_mixed_break_approval_escalates_without_keys(self):
        lines = ["python3 -I herdr-tracks/use/open_pr.py --config sf.toml --worktree w",
                 "--title-file t.txt --body-file",
                 "test/long-directory-name/pull-request-body.md --draft"]
        prompt = "\n".join(lines)
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_WORKTREE": cwd}):
            for raw, expected in ((prompt, "reject"), (" ".join(lines), "reject"),
                                  (" ".join(lines[:2]) + "\n" + lines[2], "approve")):
                verdict, reason = policy_guard.command_policy(raw, cwd, None)
                self.assertEqual(verdict, expected, reason)
        result, keys = self.handle(prompt, prompt)
        self.assertEqual((result["action"], keys), ("escalate", []))

    def test_more_than_four_uncertain_breaks_escalate_without_keys(self):
        for breaks, expected in ((4, ("approved", ["y"])), (5, ("escalate", []))):
            with self.subTest(breaks=breaks):
                prompt = "\n".join(["git status"] * (breaks + 1))
                result, keys = self.handle(prompt, prompt)
                self.assertEqual((result["action"], keys), expected)

    def test_more_than_four_uncertain_breaks_with_denied_commands_escalate_without_keys(self):
        for breaks, expected in ((4, ("rejected", ["esc"])), (5, ("escalate", []))):
            with self.subTest(breaks=breaks):
                prompt = "\n".join(["git push origin agent"] * (breaks + 1))
                result, keys = self.handle(prompt, prompt)
                self.assertEqual((result["action"], keys), expected)

    def test_unchanged_break_escalates_when_joined_command_is_denied(self):
        first = "python3 -I herdr-tracks/use/open_pr.py --config sf.toml --worktree w --title-file t.txt --body-file"
        second = "test/long-directory-name/pull-request-body.md --draft"
        prompt = first + "\n" + second
        result, keys = self.handle(prompt, prompt)
        self.assertEqual((result["action"], keys), ("escalate", []))

    def test_unchanged_break_escalates_when_joined_command_needs_escalation(self):
        prompt = "cp notes.txt\ntest/../../../../../../../../etc/long-name"
        result, keys = self.handle(prompt, prompt)
        self.assertEqual((result["action"], keys), ("escalate", []))

    def test_line_break_kept_while_a_later_fold_moves(self):
        result, keys = self.handle("git status\ngit log --oneline -5 --\nherdr-tracks/use\nsudo ls",
                                   "git status\ngit log --oneline -5 -- herdr-tracks/use\nsudo ls")
        self.assertIn((result["action"], keys), [("rejected", ["esc"]), ("escalate", [])])

    def test_partial_unwrap_leaving_a_split_path_escalates_without_keys(self):
        narrow = ("git status\nherdr-tracks/use && python3 -I herdr-tracks/\n"
                  "gates/no_comment_lint.py --range origin/agent..HEAD --repo .")
        wide = narrow.replace("\n", " ", 1)
        result, keys = self.handle(narrow, wide)
        self.assertEqual((result["action"], keys), ("escalate", []))

    def test_partial_unwrap_leaving_a_split_option_escalates_without_keys(self):
        head = "git status\nherdr-tracks/use && python3 -"
        tail = "I herdr-tracks/gates/no_comment_lint.py --range origin/agent..HEAD --repo ."
        wide = head.replace("\n", " ", 1)
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_WORKTREE": cwd}):
            for separator, expected in (("\n", "reject"), (" ", "reject"), ("", "approve")):
                verdict, reason = policy_guard.command_policy(wide + separator + tail, cwd, None)
                self.assertEqual(verdict, expected, reason)
        result, keys = self.handle(head + "\n" + tail, wide + "\n" + tail)
        self.assertEqual((result["action"], keys), ("escalate", []))

    def test_word_split_by_fold_is_restored_without_space(self):
        result, keys = self.handle("git log --oneline -5 --grep=cont\nains", "git log --oneline -5 --grep=contains")
        self.assertEqual((result["action"], result["target"], keys),
                         ("approved", "git log --oneline -5 --grep=contains", ["y"]))

    def test_expected_screen_line_break(self):
        with self.subTest(wrapped=False):
            result, keys = self.handle("git status\nsudo ls", "git status\nsudo ls", expected=True)
            self.assertNotEqual(result["action"], "approved", result)
            self.assertNotIn("y", keys)
        with self.subTest(wrapped=True):
            result, keys = self.handle("git log --oneline -5\nherdr-tracks/use", "git log --oneline -5 herdr-tracks/use",
                                       expected=True)
            self.assertEqual((result["action"], result.get("target"), keys),
                             ("approved", "git log --oneline -5 herdr-tracks/use", ["y"]))
