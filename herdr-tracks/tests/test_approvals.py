import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
import approvals  # noqa: E402
import herdr_drive  # noqa: E402
import policy  # noqa: E402
from test_send_input_prompt import SEND_INPUT  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws",
       "skill": "/s/skill", "config_dir": "/c"}
CWD = CTX["worktree"]

CODEX_SCREEN = """Would you like to run the following command?

  $ {cmd}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `x` (p)
  3. No, and tell Codex what to do differently (esc)
"""
CLAUDE_READ_SCREEN = """Read file

  Read({path})

Allow this read outside the working directories?
❯ 1. Yes, allow reading from this directory (always)
  2. No, and don't ask again
  3. No, ask again next time
  4. Yes, but ask again next time
"""
CLAUDE_TRUST_SCREEN = """Quick safety check: Is this a project you created or one you trust?
❯ 1. Yes, I trust this folder
  2. No, exit
"""
CLAUDE_HOOK_SCREEN = """  ⎿  Waiting…

{rule}
 Bash command
 Remove my throwaway probe directory
{dash}
 {command}
{dash}
 │ Hook PreToolUse:Bash requires confirmation for this command:
 │ rm 目標 {folder} 涉及 Git 工作樹
 │ {tree} [settings]
 settings.json to update hooks

 Do you want to proceed?
 ❯ 1. Yes
   2. No

 tab to amend · ctrl+x r to report unwanted prompt · esc to cancel
{rule} i7-test-writer ─
"""


def claude_hook_screen(command, folder, tree):
    return CLAUDE_HOOK_SCREEN.format(rule="─" * 80, dash="╌" * 80, command=command, folder=folder, tree=tree)


class FakeHerdr:
    def __init__(self, screen):
        self.screen, self.calls = screen, []

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": "i7-codex-builder", "pane_id": "p9"}]}}
        if args[:2] == ("pane", "read"):
            return {"raw": self.screen}
        return {}

    def keys(self):
        return [c[2:] for c in self.calls if c[:2] == ("pane", "send-keys")]


class ParseTest(unittest.TestCase):
    def test_codex_command(self):
        p = approvals.parse_prompt(CODEX_SCREEN.format(cmd="python3 -m unittest discover -s tests"))
        self.assertEqual(p["type"], "command")
        self.assertEqual(p["command"], "python3 -m unittest discover -s tests")

    def test_codex_wrapped_command_joined(self):
        scr = CODEX_SCREEN.format(cmd="git commit -m 'a'\n    -m 'b'")
        self.assertEqual(approvals.parse_prompt(scr)["command"], "git commit -m 'a' -m 'b'")

    def test_claude_read_outside(self):
        p = approvals.parse_prompt(CLAUDE_READ_SCREEN.format(path="/etc/hostname"))
        self.assertEqual((p["type"], p["path"]), ("read_outside", "/etc/hostname"))

    def test_trust_prompt(self):
        self.assertEqual(approvals.parse_prompt(CLAUDE_TRUST_SCREEN)["type"], "trust")

    def test_no_prompt(self):
        self.assertIsNone(approvals.parse_prompt("只是一般輸出\n沒有提示"))
        self.assertIsNone(approvals.parse_prompt(""))

    def test_command_prompt_without_command_is_unparsed_command(self):
        p = approvals.parse_prompt("Would you like to run the following command?\n\n› 1. Yes (y)\n")
        self.assertEqual(p["type"], "command")
        self.assertEqual(p["command"], "")


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return approvals.decide(self.pol, role, {"type": "command", "command": cmd}, CTX, CWD)

    def test_allowed_command_approved(self):
        self.assertEqual(self.d("python3 -m unittest discover -s tests")[0], "approve")

    def test_denied_command_rejected(self):
        v, why = self.d("git push origin agent")
        self.assertEqual(v, "reject")
        self.assertIn("push", why)

    def test_uncovered_non_major_rejected_major_escalates(self):
        self.assertEqual(self.d("curl -sI https://example.com")[0], "reject")
        self.assertEqual(self.d("sudo ls")[0], "escalate")

    def test_empty_command_rejected(self):
        self.assertEqual(self.d("")[0], "reject")

    def test_trust_never_approved(self):
        v, _ = approvals.decide(self.pol, "builder", {"type": "trust"}, CTX, CWD)
        self.assertEqual(v, "escalate")

    def test_read_outside_follows_path_policy(self):
        v, _ = approvals.decide(self.pol, "builder", {"type": "read_outside", "path": "/w/demo_ws/src/README.md"}, CTX, CWD)
        self.assertEqual(v, "approve")
        v, _ = approvals.decide(self.pol, "builder", {"type": "read_outside", "path": os.path.expanduser("~/.ssh/id_x")}, CTX, CWD)
        self.assertEqual(v, "reject")


class HandleTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()
        self.d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.d, ignore_errors=True))
        self.audit = os.path.join(self.d, "approvals-7.jsonl")

    def run_handle(self, screen, kind="codex", role="builder"):
        h = FakeHerdr(screen)
        res = approvals.handle(self.pol, role, kind, "i7-codex-builder", CTX, CWD, h, self.audit, now="2026-12-04T01:02:03Z")
        return res, h

    def entries(self):
        with open(self.audit, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def test_live_prompt_after_quoted_claude_question(self):
        quote = "引用片段：\n Bash command\n Run tests\n │ ls\n Do you want to proceed?\n"
        command = "python3 -m unittest discover -s tests"
        path = "/w/demo_ws/src/README.md"
        for kind, live, target, key in (
            ("codex", CODEX_SCREEN.format(cmd=command), command, "y"),
            ("claude", CLAUDE_READ_SCREEN.format(path=path), path, "4"),
        ):
            for options in ("", " ❯ 1. Yes\n", " ❯ 1. Yes\n   2. Other\n"):
                with self.subTest(kind=kind, options=options):
                    res, h = self.run_handle(quote + options + "\n" + live, kind=kind)
                    self.assertEqual(res["action"], "approved")
                    self.assertEqual(res["target"], target)
                    self.assertEqual(h.keys(), [("p9", key)])

    def test_codex_command_after_partial_claude_quote(self):
        quote = "先前的畫面片段：\n Bash command\n │ rm -rf .box/tmp/demo\n\n"
        command = "python3 -m unittest discover -s tests"
        res, h = self.run_handle(quote + CODEX_SCREEN.format(cmd=command))
        self.assertEqual(res["action"], "approved")
        self.assertEqual(res["target"], command)
        self.assertEqual(h.keys(), [("p9", "y")])

    def test_claude_hook_notifies_once_after_delayed_dismissal(self):
        folder = ".box/tmp/demo"
        h = FakeHerdr(claude_hook_screen(f"rm -rf {folder}", folder, f"{folder}/plugins"))
        stale_reads = 3
        sent = []

        def herdr(*args):
            nonlocal stale_reads
            if args[:2] == ("pane", "read") and h.keys():
                if stale_reads:
                    stale_reads -= 1
                else:
                    h.screen = "已取消指令\n"
            if args[:2] == ("agent", "prompt"):
                self.assertEqual(h.screen, "已取消指令\n")
                self.assertIn(args[2], ("i7-codex-builder", "p9"))
                sent.append(args[3])
            return h(*args)

        def handle():
            return approvals.handle(self.pol, "test_writer", "claude", "i7-codex-builder",
                                    CTX, CWD, herdr, self.audit)

        result = handle()
        if not sent:
            h.screen = "已取消指令\n"
            handle()
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertEqual(len(sent), 1, result)
        reason = f"rm 目標 {folder} 涉及 Git 工作樹 {folder}/plugins"
        self.assertIn(reason, sent[0])
        self.assertRegex(sent[0].replace(reason, ""), r"改用|改以|改成|保留|略過|跳過|替代|不要刪|避免刪|留待|不要自行刪|留給")

    def test_claude_hook_rejects_with_reason_and_alternative(self):
        for folder in (".box/tmp/demo", "/w/demo_ws/.box/tmp/test-repo"):
            with self.subTest(folder=folder):
                reason = f"rm 目標 {folder} 涉及 Git 工作樹 {folder}/plugins"
                screen = f""" Bash command
 Remove temporary folder
 │ rm -rf {folder}
 │ Hook PreToolUse:Bash requires confirmation for this command:
 │ {reason}
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
                res, h = self.run_handle(screen, kind="claude", role="test_writer")
                self.assertEqual(res["action"], "rejected")
                self.assertEqual(h.keys(), [("p9", "esc")])
                self.assertEqual(res["target"], f"rm -rf {folder}")
                self.assertIn(reason, res["basis"])
                self.assertRegex(res["basis"].replace(reason, ""), r"改用|改以|改成|保留|略過|跳過|替代|不要刪|避免刪|留待|不要自行刪|留給")
                entry = self.entries()[-1]
                self.assertEqual((entry["target"], entry["verdict"]), (res["target"], "deny"))

    def test_claude_hook_wrapped_at_60_columns_rejects_once_with_reason(self):
        rule, dash = "─" * 60, "╌" * 60
        folder = "/w/demo_ws/.box/tmp/i1000-tw2"
        screen = f"""{rule}
 Bash command
 Remove my throwaway probe directory
{dash}
 rm -rf {folder}
{dash}
 │ Hook PreToolUse:Bash requires confirmation for this
 │ command:
 │ rm 目標 {folder} 涉及 Git 工作樹
 │ {folder}/probe [settings]
 settings.json to update hooks

 Do you want to proceed?
 ❯ 1. Yes
   2. No
{rule}
"""
        res, h = self.run_handle(screen, kind="claude", role="test_writer")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertEqual(res["action"], "rejected")
        self.assertIn(f"rm 目標 {folder} 涉及 Git 工作樹 {folder}/probe", res["basis"])

    def test_claude_hook_actual_screen_rejects_with_full_reason(self):
        probe = "/w/demo_ws/.box/tmp/i1000-tw2"
        home = "/w/demo_ws/.box/tmp/i926-r2-home-codex"
        trust = "/w/demo_ws/.box/tmp/i926-r2-trust-codex"
        for command, target, folder, tree in (
                (f"rm -rf {probe}", f"rm -rf {probe}", probe, f"{probe}/probe"),
                (f"rm -rf {home}\n │  {trust}", f"rm -rf {home} {trust}", home, f"{home}/.codex/.tmp/plugins")):
            with self.subTest(target=target):
                res, h = self.run_handle(claude_hook_screen(command, folder, tree), kind="claude", role="test_writer")
                self.assertEqual(res["action"], "rejected")
                self.assertEqual(h.keys(), [("p9", "esc")])
                self.assertEqual(res["target"], target)
                reason = f"rm 目標 {folder} 涉及 Git 工作樹 {tree}"
                self.assertIn(reason, res["basis"])
                self.assertRegex(res["basis"].replace(reason, ""), r"改用|改以|改成|保留|略過|跳過|替代|不要刪|避免刪|留待|不要自行刪|留給")
                entry = self.entries()[-1]
                self.assertEqual((entry["target"], entry["verdict"]), (target, "deny"))

    def test_claude_hook_reason_is_sent_to_agent_after_rejection(self):
        probe = "/w/demo_ws/.box/tmp/i1000-tw2"
        h = FakeHerdr(claude_hook_screen(f"rm -rf {probe}", probe, f"{probe}/probe"))

        def herdr(*args):
            result = h(*args)
            if args == ("pane", "send-keys", "p9", "esc"):
                h.screen = "已取消指令\n"
            return result

        approvals.handle(self.pol, "test_writer", "claude", "i7-codex-builder", CTX, CWD, herdr, self.audit)
        self.assertEqual(h.keys(), [("p9", "esc")])
        after = h.calls[h.calls.index(("pane", "send-keys", "p9", "esc")) + 1:]
        sent = [c[3] for c in after if c[:2] == ("agent", "prompt") and c[2] in ("i7-codex-builder", "p9")]
        self.assertEqual(len(sent), 1)
        reason = f"rm 目標 {probe} 涉及 Git 工作樹 {probe}/probe"
        self.assertIn(reason, sent[0])
        self.assertRegex(sent[0].replace(reason, ""), r"改用|改以|改成|保留|略過|跳過|替代|不要刪|避免刪|留待|不要自行刪|留給")

    def test_claude_hook_actual_screen_without_title_escalates(self):
        probe = "/w/demo_ws/.box/tmp/i1000-tw2"
        screen = claude_hook_screen(f"rm -rf {probe}", probe, f"{probe}/probe")
        res, h = self.run_handle(screen.split(" Bash command\n", 1)[1], kind="claude", role="test_writer")
        self.assertEqual(h.keys(), [])
        self.assertEqual(res["action"], "escalate")
        self.assertEqual(self.entries()[-1]["action"], "escalate")

    def test_hook_truncated_at_settings_line_escalates(self):
        folder = ".box/tmp/demo"
        screen = claude_hook_screen(f"rm -rf {folder}", folder, f"{folder}/plugins")
        truncated = screen.split(" Do you want to proceed?")[0].rstrip()
        res, h = self.run_handle(truncated, kind="claude", role="test_writer")
        self.assertEqual(h.keys(), [])
        self.assertEqual(res["action"], "escalate")
        self.assertEqual([e["action"] for e in self.entries()], ["escalate"])

    def test_claude_framed_screen_without_question_escalates(self):
        rule, dash = "─" * 80, "╌" * 80
        screen = f"{rule}\n Bash command\n Run tests\n{dash}\n python3 -m unittest discover -s tests\n{dash}\n"
        res, h = self.run_handle(screen, kind="claude")
        self.assertEqual(h.keys(), [])
        self.assertEqual(res["action"], "escalate")
        self.assertEqual([e["action"] for e in self.entries()], ["escalate"])

    def test_claude_hook_overrides_allowed_command(self):
        screen = """ Bash command
 Run tests
 │ python3 -m unittest discover -s tests
 │ Hook PreToolUse:Bash requires confirmation for this command:
 │ 需要人工確認測試範圍
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        res, h = self.run_handle(screen, kind="claude")
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertIn("需要人工確認測試範圍", res["basis"])

    def test_claude_misaligned_options_escalate_without_keys(self):
        for yes, no in ((5, 7), (5, 3), (1, 7)):
            with self.subTest(yes=yes, no=no):
                screen = f""" Bash command
 List files
 │ ls
 Do you want to proceed?
{' ' * yes}❯ 1. Yes
{' ' * no}2. No
"""
                res, h = self.run_handle(screen, kind="claude")
                self.assertEqual((res["action"], h.keys()), ("escalate", []))

    def test_claude_hook_with_misaligned_options_escalates(self):
        folder = ".box/tmp/demo"
        screen = claude_hook_screen(f"rm -rf {folder}", folder, f"{folder}/plugins")
        shifted = screen.replace(" ❯ 1. Yes\n   2. No\n", "     ❯ 1. Yes\n       2. No\n")
        self.assertNotEqual(shifted, screen)
        res, h = self.run_handle(shifted, kind="claude", role="test_writer")
        self.assertEqual((res["action"], h.keys()), ("escalate", []))
        self.assertEqual([e["action"] for e in self.entries()], ["escalate"])

    def test_claude_command_approves_only_once(self):
        for command in ("python3 -m unittest discover -s tests", "python3 -m unittest\n │ discover -s tests"):
            with self.subTest(command=command):
                screen = f""" Bash command
 Run tests
 │ {command}
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
                res, h = self.run_handle(screen, kind="claude")
                self.assertEqual(res["action"], "approved")
                self.assertEqual(h.keys(), [("p9", "1")])
                self.assertEqual(res["target"], "python3 -m unittest discover -s tests")
                entry = self.entries()[-1]
                self.assertEqual((entry["target"], entry["verdict"]), (res["target"], "allow"))

    def test_claude_command_with_git_range_follows_policy(self):
        command = "git diff --name-only origin/agent...HEAD"
        screen = f""" Bash command
 List changed files
 │ {command}
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        res, h = self.run_handle(screen, kind="claude")
        self.assertEqual(res["action"], "approved")
        self.assertEqual(res["target"], command)
        self.assertEqual(h.keys(), [("p9", "1")])
        self.assertEqual([e["verdict"] for e in self.entries()], ["allow"])

    def test_claude_command_after_blank_line_is_not_approved(self):
        rule, dash = "─" * 80, "╌" * 80
        options = " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"
        for layout, screen in (
                ("bar", " Bash command\n List files\n │ ls\n\n │ rm -rf /w/other\n" + options),
                ("frame", f"{rule}\n Bash command\n List files\n{dash}\n ls\n\n rm -rf /w/other\n{dash}\n\n" + options)):
            with self.subTest(layout=layout):
                before = len(self.entries()) if os.path.exists(self.audit) else 0
                res, h = self.run_handle(screen, kind="claude")
                self.assertEqual((res["action"], h.keys()), ("escalate", []))
                self.assertEqual([(e["action"], e["verdict"]) for e in self.entries()[before:]],
                                 [("escalate", "uncovered")])

    def test_claude_short_line_before_bar_line_escalates(self):
        rule, dash = "─" * 80, "╌" * 80
        screen = f"""{rule}
 Bash command
 List files
{dash}
 ls
 │  rm -rf /w/other
{dash}

 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        res, h = self.run_handle(screen, kind="claude")
        self.assertEqual((res["action"], h.keys()), ("escalate", []))
        self.assertEqual([e["action"] for e in self.entries()], ["escalate"])

    def test_claude_command_with_unmarked_second_line_escalates(self):
        rule, dash = "─" * 80, "╌" * 80
        screen = f"""{rule}
 Bash command
 List files
{dash}
 ls
 rm -rf /w/other
{dash}

 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        res, h = self.run_handle(screen, kind="claude")
        self.assertEqual(h.keys(), [])
        self.assertEqual(res["action"], "escalate")
        self.assertEqual([e["action"] for e in self.entries()], ["escalate"])

    def test_claude_command_containing_menu_text_escalates(self):
        rule, dash = "─" * 80, "╌" * 80
        options = " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"
        for name, content in (
                ("options", " │  ❯ 1. Yes\n │    2. No\n"),
                ("question", " │  Do you want to proceed?\n"),
                ("group", options)):
            with self.subTest(content=name):
                before = len(self.entries()) if os.path.exists(self.audit) else 0
                screen = f"{rule}\n Bash command\n List files\n{dash}\n ls\n{content}{dash}\n\n{options}"
                res, h = self.run_handle(screen, kind="claude")
                self.assertEqual(h.keys(), [])
                self.assertEqual(res["action"], "escalate")
                self.assertEqual([e["action"] for e in self.entries()[before:]], ["escalate"])

    def test_claude_indented_quote_without_live_prompt_sends_no_key(self):
        rule, dash = "─" * 80, "╌" * 80
        screen = f"""{rule}
 Bash command
 Run tests
{dash}
 python3 -m unittest discover -s tests
{dash}

 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        quoted = "".join(f"    {line}\n" if line else "\n" for line in screen.splitlines())
        res, h = self.run_handle("引用畫面：\n" + quoted, kind="claude")
        self.assertEqual(h.keys(), [])
        self.assertIn(res["action"], ("none", "escalate"))

    def test_claude_two_questions_in_same_region_escalates(self):
        prompt = """ Bash command
 Run tests
 │ python3 -m unittest discover -s tests
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        res, h = self.run_handle("引用畫面：\n" + prompt + "以上是引用。\n" + prompt, kind="claude")
        self.assertEqual(h.keys(), [])
        self.assertEqual(res["action"], "escalate")
        self.assertEqual([e["action"] for e in self.entries()], ["escalate"])

    def test_claude_command_rejects_policy_violation(self):
        screen = """ Bash command
 Push changes
 │ git push origin agent
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        res, h = self.run_handle(screen, kind="claude")
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertEqual(self.entries()[0]["verdict"], "deny")

    def test_claude_incomplete_command_escalates_without_keys(self):
        screen = """ Bash command
 Run tests
 │ python3 -m unittest discover -s tests
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        quoted = "使用者引用畫面：\n```\n" + screen + "```\n請說明以上畫面。\n"
        for partial in (screen.split("\n", 1)[1], screen.split("   2. No")[0],
                        screen.replace("discover -s tests", "…"), quoted + screen.split("\n", 1)[1]):
            with self.subTest(partial=partial):
                res, h = self.run_handle(partial, kind="claude")
                self.assertEqual(h.keys(), [])
                self.assertEqual(res["action"], "escalate")
                self.assertEqual(self.entries()[-1]["action"], "escalate")

    def test_claude_quoted_prompt_cannot_override_live_command(self):
        quoted = """使用者引用畫面：
```
     Bash command
     Run tests
     │ python3 -m unittest discover -s tests
     Do you want to proceed?
     ❯ 1. Yes
       2. No
```
請解釋以上範例。
"""
        _, h = self.run_handle(quoted, kind="claude")
        self.assertEqual(h.keys(), [])
        live = """ Bash command
 Push changes
 │ git push origin agent
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        res, h = self.run_handle(quoted + live, kind="claude")
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(res["target"], "git push origin agent")
        self.assertEqual(h.keys(), [("p9", "esc")])

    def test_claude_live_prompt_after_other_quote_decides_key(self):
        path = "/w/demo_ws/src/README.md"
        partial = "使用者引用畫面：\n Bash command\n Run tests\n │ ls\n\n"
        codex = "使用者引用畫面：\n" + CODEX_SCREEN.format(cmd="python3 -m unittest discover -s tests") + "\n"
        push = """ Bash command
 Push changes
 │ git push origin agent
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""
        for screen, action, target, key in (
                (partial + CLAUDE_READ_SCREEN.format(path=path), "approved", path, "4"),
                (codex + push, "rejected", "git push origin agent", "esc")):
            with self.subTest(target=target):
                res, h = self.run_handle(screen, kind="claude")
                self.assertEqual(res["action"], action)
                self.assertEqual(res["target"], target)
                self.assertEqual(h.keys(), [("p9", key)])

    def test_allowed_codex_command_sends_y_and_logs(self):
        res, h = self.run_handle(CODEX_SCREEN.format(cmd="python3 -m unittest discover -s tests"))
        self.assertEqual(res["action"], "approved")
        self.assertEqual(h.keys(), [("p9", "y")])
        e = self.entries()
        self.assertEqual(len(e), 1)
        self.assertEqual((e[0]["role"], e[0]["action"], e[0]["verdict"]), ("builder", "approved", "allow"))
        self.assertEqual(e[0]["ts"], "2026-12-04T01:02:03Z")

    def test_terminal_input_rejected_with_noninteractive_alternative(self):
        res, h = self.run_handle(SEND_INPUT, role="test_writer")
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertRegex(res["basis"], r"git add\s+(?!-)[^\s]+|git commit\s+-(?:m|F)\b")

    def test_denied_command_sends_esc_not_y(self):
        res, h = self.run_handle(CODEX_SCREEN.format(cmd="git push origin agent"))
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertEqual(self.entries()[0]["verdict"], "deny")

    def test_uncovered_non_major_sends_esc(self):
        res, h = self.run_handle(CODEX_SCREEN.format(cmd="curl -sI https://example.com"))
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])

    def test_major_sends_nothing_and_escalates(self):
        res, h = self.run_handle(CODEX_SCREEN.format(cmd="sudo ls"))
        self.assertEqual(res["action"], "escalate")
        self.assertEqual(h.keys(), [])
        self.assertEqual(self.entries()[0]["verdict"], "uncovered")

    def test_trust_prompt_sends_nothing(self):
        res, h = self.run_handle(CLAUDE_TRUST_SCREEN, kind="claude")
        self.assertEqual(res["action"], "escalate")
        self.assertEqual(h.keys(), [])

    def test_claude_read_outside_uses_key_4(self):
        res, h = self.run_handle(CLAUDE_READ_SCREEN.format(path="/w/demo_ws/src/README.md"), kind="claude")
        self.assertEqual(res["action"], "approved")
        self.assertEqual(h.keys(), [("p9", "4")])

    def test_no_prompt_does_nothing_and_logs_nothing(self):
        res, h = self.run_handle("一般輸出")
        self.assertEqual(res["action"], "none")
        self.assertEqual(h.keys(), [])
        self.assertFalse(os.path.exists(self.audit))

    def test_never_sends_permanent_approval_keys(self):
        for scr, kind in ((CODEX_SCREEN.format(cmd="python3 -m unittest"), "codex"),
                          (CODEX_SCREEN.format(cmd="git push origin main"), "codex"),
                          (CLAUDE_READ_SCREEN.format(path="/w/demo_ws/src/a"), "claude"),
                          (CLAUDE_READ_SCREEN.format(path=os.path.expanduser("~/.ssh/x")), "claude")):
            _, h = self.run_handle(scr, kind=kind)
            for _pane, k in h.keys():
                self.assertNotIn(k, ("p", "1", "2", "enter", "Enter", "ctrl-c"))

    def test_audit_redacts_token_and_home_path(self):
        cmd = "echo ghp_" + "a" * 30 + " > /ho" "me/someone/x"
        self.run_handle(CODEX_SCREEN.format(cmd=cmd))
        raw = open(self.audit, encoding="utf-8").read()
        self.assertNotIn("ghp_" + "a" * 30, raw)
        self.assertNotIn("/ho" "me/someone", raw)

    def test_audit_target_is_truncated(self):
        self.run_handle(CODEX_SCREEN.format(cmd="python3 -m unittest " + "x" * 400))
        self.assertLessEqual(len(self.entries()[0]["target"]), 123)


class SendGuardTest(unittest.TestCase):
    def test_only_single_approval_and_cancel_keys_can_be_sent(self):
        self.assertEqual(set(approvals.ALLOWED_KEYS), {"y", "4", "esc", "1"})
        h = FakeHerdr("")
        for bad in ("p", "2", "3", "enter", "ctrl-c"):
            with self.assertRaises(ValueError):
                approvals._send(h, "p9", bad)
        self.assertEqual(h.keys(), [])

    def test_send_keys_only_in_approvals_module(self):
        for fn, path in _paths.code_files():
            if fn == "approvals.py":
                continue
            src = open(path, encoding="utf-8").read()
            code = "\n".join(l for l in src.splitlines() if not l.strip().startswith("#"))
            if fn == "herdr_drive.py":
                self.assertEqual(code.count("send-keys"), 1, "herdr_drive 只有 prompt_agent 可以送按鍵")
                self.assertEqual(set(herdr_drive.CLEAR_INPUT_KEY.values()), {"ctrl+u"})
                continue
            self.assertNotIn("send-keys", code, f"{fn} 不得直接送按鍵；核准一律經 approvals.py")


class AuditFormatTest(unittest.TestCase):
    def write(self, entries):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        p = os.path.join(d, "a.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        return p

    E = [{"ts": "2026-12-04T01:02:03Z", "role": "builder", "type": "command", "action": "approved",
          "verdict": "allow", "target": "python3 -m unittest", "basis": "允許：測試指令"},
         {"ts": "2026-12-04T01:03:03Z", "role": "builder", "type": "command", "action": "rejected",
          "verdict": "deny", "target": "git push origin agent", "basis": "不得直接 push"},
         {"ts": "2026-12-04T01:04:03Z", "role": "builder", "type": "trust", "action": "escalate",
          "verdict": "uncovered", "target": "", "basis": "信任資料夾由使用者處理"}]

    def test_section_has_summary_and_rows(self):
        s = approvals.audit_section(self.write(self.E))
        self.assertTrue(s.startswith("## 核准紀錄"))
        self.assertIn("共 3 次：批准 1、拒絕 1、上報 1", s)
        self.assertIn("git push origin agent", s)
        self.assertEqual(len([l for l in s.splitlines() if l.startswith("| 2026")]), 3)

    def test_missing_or_empty_file_gives_empty_section(self):
        self.assertEqual(approvals.audit_section("/nonexistent/a.jsonl"), "")
        self.assertEqual(approvals.audit_section(self.write([])), "")

    def test_section_has_no_agent_name(self):
        s = approvals.audit_section(self.write(self.E))
        self.assertNotRegex(s, r"(?i)codex|claude|agy|gpt")

    def test_pii_in_audit_is_masked_in_section(self):
        e = dict(self.E[0], target="cat /ho" "me/someone/.bashrc")
        s = approvals.audit_section(self.write([e]))
        self.assertNotIn("/ho" "me/someone", s)


class CliTest(unittest.TestCase):
    def test_exit_codes(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        audit = os.path.join(d, "a.jsonl")
        base = ["handle", "--agent", "i7-codex-builder", "--kind", "codex", "--role", "builder",
                "--worktree", CTX["worktree"], "--ws", CTX["ws"], "--box", CTX["box"], "--cwd", CWD,
                "--audit-file", audit]
        cases = ((CODEX_SCREEN.format(cmd="python3 -m unittest"), 0),
                 (CODEX_SCREEN.format(cmd="git push origin agent"), 2),
                 (CODEX_SCREEN.format(cmd="curl -sI https://example.com"), 2),
                 (CODEX_SCREEN.format(cmd="sudo ls"), 3),
                 ("一般輸出", 4))
        for scr, want in cases:
            out = io.StringIO()
            with redirect_stdout(out):
                rc = approvals.main(base, herdr=FakeHerdr(scr))
            self.assertEqual(rc, want, out.getvalue())
            json.loads(out.getvalue().splitlines()[0])


if __name__ == "__main__":
    unittest.main()
