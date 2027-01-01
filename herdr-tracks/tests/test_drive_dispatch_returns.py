import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import idle_pane
import herdr_drive as hd  # noqa: E402
from test_drive_login_screen import COMPOSER  # noqa: E402


class DispatchReturnsTest(unittest.TestCase):
    TURN_S = 600

    def test_poll_zero_dispatch_returns_once_the_agent_has_started(self):
        tmp = _paths.tmpdir()
        paths = {k: os.path.join(tmp, k) for k in ("task.md", "schema.json")}
        for path in paths.values():
            with open(path, "w", encoding="utf-8") as f:
                f.write("{}")
        spent = []

        def fake_herdr(*a, **k):
            if a[:2] == ("agent", "read"):
                return {"raw": COMPOSER["claude"]}
            if a[:2] == ("agent", "prompt"):
                states = [a[i + 1] for i, x in enumerate(a) if x == "--until"] or ["idle", "done", "blocked"]
                spent.append(1 if "working" in states else self.TURN_S)
            return {}
        argv = ["herdr_drive.py", "--name", "i7-claude-tester", "--task-file", paths["task.md"], "--schema-file",
                paths["schema.json"], "--tab", "i7", "--kind", "claude", "--box", tmp, "--cwd", tmp, "--poll-s", "0"]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(hd, "ensure_agent"), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd, "agent_status", return_value="working"), \
                mock.patch.object(hd, "screen", return_value=""), \
                mock.patch.object(hd, "box_in_worktree", return_value=False), \
                mock.patch.object(hd.time, "sleep"), redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            hd.main()
        self.assertEqual(cm.exception.code, 5, out.getvalue())
        self.assertEqual(len(spent), 1)
        self.assertLess(spent[0], self.TURN_S)


HOOK_REVIEW = """  PreToolUse hooks
  1 hook needs review before it can run.
› [x]  1  Unnamed hook
  [!]  2  Unnamed hook · new
  Trust     Trusted
  space/enter toggle · esc back"""


class CodexHookReviewTest(unittest.TestCase):
    READS = ("read", "wait", "get", "list", "wait-output", "process-info")

    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.task, self.schema = (os.path.join(self.tmp, name) for name in ("task.md", "schema.json"))
        for path in (self.task, self.schema):
            with open(path, "w", encoding="utf-8") as f:
                f.write("{}")

    def dispatch(self, screen, poll_s=0, startup=False, after_wait=None):
        sent = []
        started = False

        def run(argv, **kwargs):
            nonlocal started, screen
            self.assertEqual(argv[0], "herdr")
            args = tuple(argv[1:])
            command = args[:2]
            if command == ("agent", "get") and not started:
                return subprocess.CompletedProcess(argv, 1, "", "agent not found")
            if command == ("pane", "process-info"):
                return subprocess.CompletedProcess(argv, 0, json.dumps(idle_pane()), "")
            if command == ("pane", "run") and not started:
                return subprocess.CompletedProcess(argv, 0, "{}", "")
            if command == ("agent", "start") and not started:
                started = True
                if startup:
                    return subprocess.CompletedProcess(argv, 1, "", "agent_not_ready: blocked during startup")
            elif args[1] not in self.READS:
                sent.append(args)
            if command == ("agent", "wait") and after_wait:
                screen = after_wait
            if args[1] == "read":
                return subprocess.CompletedProcess(argv, 0, screen, "")
            agent = {"agent_status": "idle", "pane_id": "p"}
            return subprocess.CompletedProcess(argv, 0, json.dumps({"result": {"agent": agent}}), "")

        argv = ["herdr_drive.py", "--name", "i7-codex-tester", "--task-file", self.task, "--schema-file", self.schema,
                "--use-pane", "p", "--gh-user", "u", "--kind", "codex",
                "--box", self.tmp, "--cwd", self.tmp, "--poll-s", str(poll_s)]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(hd.bounded_run, "run", side_effect=run), \
                redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            hd.main()
        return cm.exception.code, json.loads(out.getvalue()), sent

    def assert_review(self, screen, startup=False):
        code, result, sent = self.dispatch(screen, startup=startup)
        self.assertEqual(sent, [], result)
        self.assertEqual((code, result["status"]), (3, "blocked"), result)
        self.assertEqual(result["reason"], "codex_hook_review")
        self.assertIn(f"""cd {self.tmp} && codex --no-daemon -c 'project_root_markers=[".herdr-tracks"]'""",
                      result["hint"])
        self.assertIn("Trust all", result["hint"])

    def test_codex_hook_review_at_startup_names_the_trust_command_and_gets_no_keys(self):
        self.assert_review(HOOK_REVIEW, startup=True)

    def test_codex_hook_review_blocks_before_any_input(self):
        self.assert_review(HOOK_REVIEW)

    def test_review_appearing_while_waiting_prevents_a_second_prompt(self):
        code, result, sent = self.dispatch("› ", poll_s=60, after_wait=HOOK_REVIEW)
        self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
        self.assertEqual((code, result["reason"]), (3, "codex_hook_review"), result)

    MENU = """Hooks need review
2 hooks are new or changed
1. Review hooks
2. Trust all and continue"""

    def test_hook_menu_blocks_startup_without_input(self):
        self.assert_review(self.MENU, startup=True)

    def test_hook_menu_blocks_dispatch_without_input(self):
        self.assert_review(self.MENU)

    def test_hook_menu_with_cursor_and_any_hook_count_blocks_without_input(self):
        for count in ("1 hook is new or changed", "2 hooks are new or changed"):
            menu = (f"  Hooks need review\n  {count}.\n\n› 1. Review hooks\n  2. Trust all and continue\n"
                    "  3. Continue without trusting (hooks won't run)")
            for startup in (True, False):
                with self.subTest(count=count, startup=startup):
                    self.assert_review(menu, startup=startup)

    def test_hook_menu_appearing_while_waiting_prevents_a_second_prompt(self):
        code, result, sent = self.dispatch("› ", poll_s=60, after_wait=self.MENU)
        self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
        self.assertEqual((code, result.get("reason")), (3, "codex_hook_review"), result)

    def test_inline_hook_menu_quote_allows_dispatch(self):
        code, result, sent = self.dispatch("文件寫著 Hooks need review，選項為 1. Review hooks 2. Trust all and continue。\n› ")
        self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
        self.assertEqual(code, 5, result)

    def test_inline_hook_list_quote_allows_dispatch(self):
        for keys in ("space/enter toggle · esc back", "t trust · esc back", "t trust all · enter review · esc close"):
            with self.subTest(keys=keys):
                code, result, sent = self.dispatch(f"文件寫著 1 hook needs review before it can run.，按鍵為 {keys}。\n› ")
                self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
                self.assertEqual(code, 5, result)

    def test_trust_shortcuts_stop_input_at_startup_dispatch_and_wait(self):
        screens = (
            HOOK_REVIEW.replace("space/enter toggle", "t trust"),
            "Hooks\n2 hooks need review before they can run.\nt trust all · enter review · esc close",
        )
        for screen in screens:
            for startup in (True, False):
                with self.subTest(screen=screen, startup=startup):
                    self.assert_review(screen, startup=startup)
            with self.subTest(screen=screen, waiting=True):
                code, result, sent = self.dispatch("› ", poll_s=60, after_wait=screen)
                self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
                self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "codex_hook_review"))
                self.assertIn("codex --no-daemon", result["hint"])
                self.assertIn("Trust all", result["hint"])

    EVENTS_PAGE = """
  Hooks
  Lifecycle hooks from config and enabled plugins.

  ⚠ 1 hook needs review before it can run.

  Event                 Installed   Active      Review      Description

› PreToolUse            1           0           1           Before a tool executes
  PermissionRequest     0           0           0           When permission is requested
  PostToolUse           0           0           0           After a tool executes
  PreCompact            0           0           0           Before context compaction
  PostCompact           0           0           0           After context compaction
  SessionStart          0           0           0           When a new session starts
  SessionEnd            0           0           0           Right before a session ends
  UserPromptSubmit      0           0           0           When the user submits a prompt
↓

  t trust all · enter review · esc close"""

    UNTRUSTED_HOOK_PAGE = """
  PreToolUse hooks
  1 hook needs review before it can run.

› [!]  1  Unnamed hook · new

  Event     PreToolUse
  Matcher   Bash
  Source    User config - /tmp/hooks.json
  Command   /tmp/pre-tool-use-check.sh
  Mode      Sync
  Timeout   30s
  Trust     New hook - review required


  t trust · esc back"""

    MANAGED_HOOK_PAGE = """
  PreToolUse hooks
  1 hook needs review before it can run.

› [x]  1  Unnamed hook
  [!]  2  Unnamed hook · new

  Event     PreToolUse
  Matcher   Bash
  Source    Admin config
  Command   /enterprise/hooks/pre-tool-use.sh
  Mode      Sync
  Timeout   30s
  Trust     Managed


  Managed (always on) · esc back"""

    def test_every_full_size_review_page_stops_input_at_startup_dispatch_and_wait(self):
        pages = {"events": self.EVENTS_PAGE, "untrusted hook": self.UNTRUSTED_HOOK_PAGE,
                 "managed hook": self.MANAGED_HOOK_PAGE}
        for name, page in pages.items():
            screen = "\n".join(line.ljust(112) for line in page.splitlines())
            for startup in (True, False):
                with self.subTest(page=name, startup=startup):
                    self.assert_review(screen, startup=startup)
            with self.subTest(page=name, waiting=True), mock.patch.object(hd.time, "sleep"):
                code, result, sent = self.dispatch("› ", poll_s=60, after_wait=screen)
                self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
                self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "codex_hook_review"))

    def test_multiline_menu_quote_allows_one_task(self):
        code, result, sent = self.dispatch(f"文件中的提示如下：\n{self.MENU}\n› ")
        self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
        self.assertIn(self.task, sent[0][3])
        self.assertEqual(code, 5, result)

    def test_multiline_list_quote_allows_one_task(self):
        code, result, sent = self.dispatch(f"文件中的提示如下：\n{HOOK_REVIEW}\n› ")
        self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
        self.assertIn(self.task, sent[0][3])
        self.assertEqual(code, 5, result)

    NARROW_STARTUP_MENU = """
  Hooks need review
  2 hooks are new or changed.
  Hooks can run outside the sandbox
  after you trust them.


› 1. Review hooks
  2. Trust all and continue
  3. Continue without trusting (hooks
     won't run)

  enter confirm · esc skip"""

    WIDE_STARTUP_MENU = """
  Hooks need review
  2 hooks are new or changed.
  Hooks can run outside the sandbox after you trust them.


› 1. Review hooks
  2. Trust all and continue
  3. Continue without trusting (hooks won't run)

  enter confirm · esc skip"""

    def test_full_startup_menu_with_key_hints_and_blank_rows_stops_input(self):
        for name, menu in (("narrow", self.NARROW_STARTUP_MENU), ("wide", self.WIDE_STARTUP_MENU)):
            screen = menu + "\n" + "   \n" * 5
            for startup in (True, False):
                with self.subTest(menu=name, startup=startup):
                    self.assert_review(screen, startup=startup)
            with self.subTest(menu=name, waiting=True), mock.patch.object(hd.time, "sleep"):
                code, result, sent = self.dispatch("› ", poll_s=60, after_wait=screen)
                self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
                self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "codex_hook_review"))

    def test_quoted_review_allows_one_task_only_with_composer(self):
        quotes = {"menu": self.MENU, "full menu": self.NARROW_STARTUP_MENU,
                  "list": HOOK_REVIEW, "events": self.EVENTS_PAGE,
                  "untrusted hook": self.UNTRUSTED_HOOK_PAGE, "managed hook": self.MANAGED_HOOK_PAGE}
        endings = {"text": "以上為畫面說明。",
                   "empty_composer": "以上為畫面說明。\n\n› ",
                   "composer": "› Ask Codex to do anything\n\n\n  ? for shortcuts          100% context left  "}
        for name, quote in quotes.items():
            for kind, ending in endings.items():
                with self.subTest(quote=name, ending=kind):
                    code, result, sent = self.dispatch(f"文件中的提示如下：\n{quote}\n\n{ending}")
                    if kind == "text":
                        self.assertEqual(sent, [], result)
                        self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "unknown"))
                        continue
                    self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
                    self.assertIn(self.task, sent[0][3])
                    self.assertEqual(code, 5, result)

    def test_quoted_review_text_does_not_block_dispatch(self):
        for quote in ("1 hook needs review before it can run.", "Hooks need review"):
            with self.subTest(quote=quote):
                code, result, sent = self.dispatch(f"文件中的提示如下：\n{quote}\n› ")
                self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
                self.assertEqual(code, 5, result)

    def test_same_command_delivers_the_task_once_after_the_user_trusts_the_hooks(self):
        self.dispatch(HOOK_REVIEW)
        code, result, sent = self.dispatch("› ")
        self.assertEqual([args[:2] for args in sent], [("agent", "prompt")], result)
        self.assertIn(self.task, sent[0][3])
        self.assertEqual(code, 5, result)

    def test_retry_after_an_invalid_result_sends_nothing_into_the_review_screen(self):
        code, result, sent = self.dispatch("› ")
        self.assertEqual((code, len(sent)), (5, 1), result)
        code, result, sent = self.dispatch(HOOK_REVIEW, poll_s=60)
        self.assertEqual(sent, [], result)
        self.assertEqual((code, result["status"]), (3, "blocked"), result)
        self.assertIn("Trust all", result["hint"])


if __name__ == "__main__":
    unittest.main()
