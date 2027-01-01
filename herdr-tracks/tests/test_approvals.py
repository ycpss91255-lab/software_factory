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
from idle_screens import COMPOSER  # noqa: E402
from test_send_input_prompt import SEND_INPUT  # noqa: E402

CANCELLED_SCREEN = "已取消指令\n" + COMPOSER["claude"]

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws",
       "skill": "/s/skill", "config_dir": "/c"}
CWD = CTX["worktree"]
HOOK_CANCELLED_SCREEN = "已取消指令\n────────────────────\n❯ \n────────────────────\n"

CODEX_SCREEN = """  Would you like to run the following command?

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
        p = approvals.parse_prompt("  Would you like to run the following command?\n\n› 1. Yes (y)\n")
        self.assertEqual(p["type"], "command")
        self.assertEqual(p["command"], "")


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return approvals.decide(self.pol, role, {"type": "command", "command": cmd}, CTX, CWD)

    def test_allowed_command_approved(self):
        self.assertEqual(self.d("python3 -m unittest discover -s tests -p test_a.py")[0], "approve")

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

    def hook_screen(self, command, reason, border="╌", width=80):
        rule = "─" * width
        divider = border * width
        marker = "Hook PreToolUse:Bash requires confirmation for this command:"
        footer = "tab to amend · ctrl+x r to report unwanted prompt · esc to cancel"
        if width == 60:
            marker = marker.replace(" command:", "\n │ command:")
            footer = footer.replace(" cancel", "\n cancel")
        return f"""{rule}
 Bash command
 Run command
{divider}
 {command}
{divider}
 │ {marker}
 │ {reason} [settings]
 settings.json to update hooks

 Do you want to proceed?
 ❯ 1. Yes
   2. No

 {footer}
{"─" * (width - 17)} i7-test-writer ─
"""

    def test_hook_allowed_once(self):
        command = "python3 -m unittest discover -s tests -p test_a.py"
        for border in ("╌", "─"):
            with self.subTest(border=border):
                screen = self.hook_screen(command, "確認測試範圍", border)
                result, h = self.run_handle(screen, kind="claude")
                self.assertEqual(result["action"], "approved")
                self.assertEqual(h.keys(), [("p9", "1")])
                self.assertEqual(result["target"], command)

    def test_hook_rejected_with_reason(self):
        for cancelled in (CANCELLED_SCREEN, HOOK_CANCELLED_SCREEN):
            folder = "/w/demo_ws/src/vendor"
            home = "/w/demo_ws/src/i926-home"
            trust = "/w/demo_ws/src/third_party/i926-r2-trust-codex-home"
            for width, command, root, tree in (
                (60, f"rm -rf {folder}", folder, f"{folder}/probe"),
                (80, f"│ rm -rf {home}\n │  {trust}", home, f"{home}/.codex/.tmp/plugins"),
            ):
                with self.subTest(width=width):
                    reason = f"rm 目標 {root} 涉及 Git 工作樹"
                    h = FakeHerdr(self.hook_screen(command, f"{reason}\n │ {tree}", width=width))

                    def herdr(*args):
                        result = h(*args)
                        if args == ("pane", "send-keys", "p9", "esc"):
                            h.screen = cancelled
                        return result

                    result = approvals.handle(self.pol, "test_writer", "claude", "i7-codex-builder",
                                              CTX, CWD, herdr, self.audit)
                    self.assertEqual(result["action"], "rejected")
                    self.assertEqual(h.keys(), [("p9", "esc")])
                    self.assertEqual(result["target"], command.removeprefix("│ ").replace("\n │  ", " "))
                    self.assertIn(f"{reason} {tree}", result["basis"])
                    after = h.calls[h.calls.index(("pane", "send-keys", "p9", "esc")) + 1:]
                    sent = [c[3] for c in after if c[:2] == ("agent", "prompt") and c[2] in ("i7-codex-builder", "p9")]
                    self.assertEqual(len(sent), 1)
                    self.assertIn(f"{reason} {tree}", sent[0])

    def test_hook_ambiguous_escalates_without_keys(self):
        command = "python3 -m unittest discover -s tests"
        screen = self.hook_screen(command, "確認測試範圍")
        for case, ambiguous in {
            "missing title": screen.split(" Bash command\n")[1],
            "missing option": screen.split("   2. No")[0],
            "wrong column": screen.replace("   2. No", "  2. No"),
            "blank line": screen.replace(command, command + "\n\n git push origin agent"),
            "uncertain wrap": screen.replace(command, command + "\n │  git push"),
            "embedded question": screen.replace(command, "echo 'Do you want to proceed?'"),
            "embedded option": screen.replace(command, "echo '❯ 1. Yes'"),
            "duplicate question": screen.replace(" ❯", " Do you want to proceed?\n ❯"),
            "broken marker": screen.replace("this command:", "this\n command:"),
            "quoted prompt": "引用完整畫面\n" + screen + "以上為引用\n" + screen.split(" Bash command\n")[1],
        }.items():
            with self.subTest(case=case):
                result, h = self.run_handle(ambiguous, kind="claude")
                self.assertEqual(h.keys(), [])
                self.assertEqual(result["action"], "escalate")

    def test_hook_allows_deleting_own_box_folder_once(self):
        home = "/w/demo_ws/.box/tmp/i926-r2-home-codex"
        trust = "/w/demo_ws/.box/tmp/i926-r2-trust-codex"
        reason = f"rm 目標 {home} 涉及 Git 工作樹\n │ {home}/.codex/.tmp/plugins"
        screen = self.hook_screen(f"│ rm -rf {home}\n │  {trust}", reason)
        result, h = self.run_handle(screen, kind="claude", role="test_writer")
        self.assertEqual(result["action"], "approved")
        self.assertEqual(h.keys(), [("p9", "1")])
        self.assertEqual(result["target"], f"rm -rf {home} {trust}")

    def test_hook_rejects_forbidden_target_on_continuation(self):
        first = "/w/demo_ws/.box/tmp/i926-r2-home-codex"
        second = "/w/demo_ws/src/third_party/i926-vendor"
        reason = f"rm 目標 {second} 涉及 Git 工作樹 {second}"
        wrapped = reason.replace("工作樹 ", "工作樹\n │ ")
        screen = self.hook_screen(f"│ rm -rf {first}\n │  {second}", wrapped, border="─")
        result, h = self.run_handle(screen, kind="claude", role="test_writer")
        self.assertEqual(result["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertEqual(result["target"], f"rm -rf {first} {second}")
        self.assertIn(reason, result["basis"])

    def test_hook_decision_is_logged_once(self):
        denied = "rm -rf /w/demo_ws/src/vendor"
        allowed = "python3 -m unittest discover -s tests -p test_a.py"
        for border in ("╌", "─"):
            screen = self.hook_screen(allowed, "確認測試範圍", border)
            for action, verdict, target, shown in (
                ("approved", "allow", allowed, screen),
                ("rejected", "deny", denied, self.hook_screen(denied, "確認刪除範圍", border)),
                ("escalate", "uncovered", None, screen.replace("   2. No\n", "")),
            ):
                with self.subTest(border=border, action=action):
                    before = len(self.entries()) if os.path.exists(self.audit) else 0
                    h = FakeHerdr(shown)

                    def herdr(*args):
                        result = h(*args)
                        if args[:2] == ("pane", "send-keys"):
                            h.screen = "一般輸出\n"
                        return result

                    result = approvals.handle(self.pol, "builder", "claude", "i7-codex-builder",
                                              CTX, CWD, herdr, self.audit)
                    self.assertEqual(result["action"], action)
                    logged = self.entries()[before:]
                    self.assertEqual([(e["action"], e["verdict"]) for e in logged], [(action, verdict)])
                    if target:
                        self.assertEqual(logged[0]["target"], target)

    def test_hook_reason_waits_for_the_prompt_to_close(self):
        for cancelled in (CANCELLED_SCREEN, HOOK_CANCELLED_SCREEN):
            for stale_reads, notices in ((3, 1), (None, 0)):
                with self.subTest(stale_reads=stale_reads):
                    h = FakeHerdr(self.hook_screen("rm -rf /w/demo_ws/src/vendor", "確認刪除範圍"))
                    left, sent = stale_reads, []

                    def herdr(*args):
                        nonlocal left
                        if args[:2] == ("pane", "read") and h.keys() and left is not None:
                            if left == 0:
                                h.screen = cancelled
                            else:
                                left -= 1
                        if args[:2] == ("agent", "prompt"):
                            sent.append((h.screen, args[3]))
                        return h(*args)

                    result = approvals.handle(self.pol, "builder", "claude", "i7-codex-builder",
                                              CTX, CWD, herdr, self.audit)
                    self.assertEqual(result["action"], "rejected")
                    self.assertEqual(h.keys(), [("p9", "esc")])
                    if cancelled == CANCELLED_SCREEN:
                        self.assertEqual([screen for screen, _ in sent], [CANCELLED_SCREEN] * notices)
                    else:
                        self.assertEqual([screen for screen, _ in sent], [HOOK_CANCELLED_SCREEN] * notices)
                    for _, text in sent:
                        self.assertIn("確認刪除範圍", text)

    def test_hook_unclear_layout_escalates_without_keys(self):
        command = "python3 -m unittest discover -s tests"
        screen = self.hook_screen(command, "確認測試範圍")
        divider = "╌" * 98
        scrolled = f""" 清除本輪自建的實驗副本
{divider}
 │ rm -rf /w/demo_ws/.box/i999-r16-proto /w/demo_ws/.box/i999-r16-narrow
 │  /w/demo_ws/.box/i999-r16-red-only.py /w/demo_ws/.box/i999-r16-full.py
{divider}
 │ Hook PreToolUse:Bash requires confirmation for this command:
 │ rm 目標 /w/demo_ws/.box/i999-r16-proto 涉及 Git 工作樹
 │ /w/demo_ws/.box/i999-r16-proto [settings]
 settings.json to update hooks

 Do you want to proceed?
 ❯ 1. Yes
   2. No
 ↑ 2 more lines
 tab to amend · ctrl+x r to report unwanted prompt · esc to cancel
{"─" * 72} sf-i999-test-writer-r16 ─
"""
        for case, unclear in {
            "scrolled title": scrolled,
            "unmarked second line": screen.replace(command, "ls\n rm -rf /w/other"),
            "missing question": screen.replace(" Do you want to proceed?\n", ""),
            "shifted question": screen.replace(" Do you want", "   Do you want"),
            "shifted options": screen.replace(" ❯ 1. Yes\n   2. No", "     ❯ 1. Yes\n       2. No"),
        }.items():
            with self.subTest(case=case):
                self.assertNotEqual(unclear, screen)
                result, h = self.run_handle(unclear, kind="claude")
                self.assertEqual(h.keys(), [])
                self.assertEqual(result["action"], "escalate")

    def test_hook_prompt_below_indented_quote_is_handled_once(self):
        command = "python3 -m unittest discover -s tests -p test_a.py"
        quoted = self.hook_screen("rm -rf /w/demo_ws/src/vendor", "確認刪除範圍")
        quoted = "引用畫面：\n" + "".join(f"    {line}\n" for line in quoted.splitlines()) + "\n"
        _, h = self.run_handle(quoted + "一般輸出\n", kind="claude")
        self.assertEqual(h.keys(), [])
        result, h = self.run_handle(quoted + self.hook_screen(command, "確認測試範圍"), kind="claude")
        self.assertEqual(result["action"], "approved")
        self.assertEqual(h.keys(), [("p9", "1")])
        self.assertEqual(result["target"], command)

    def test_hook_indented_second_line_escalates_without_keys(self):
        first = "python3 -m unittest discover -s tests -p test_a_rather_long_file_name_xx.py"
        for indent in ("  ", "    "):
            with self.subTest(indent=len(indent)):
                screen = self.hook_screen(f"│ {first}\n │ {indent}sudo ls", "確認測試範圍")
                result, h = self.run_handle(screen, kind="claude")
                self.assertEqual(h.keys(), [])
                self.assertEqual(result["action"], "escalate")

    def test_hook_rejection_below_indented_quote_sends_reason(self):
        for cancelled in (CANCELLED_SCREEN, HOOK_CANCELLED_SCREEN):
            quoted = self.hook_screen("python3 -m unittest discover -s tests", "確認測試範圍")
            quoted = "引用畫面：\n" + "".join(f"    {line}\n" for line in quoted.splitlines()) + "\n"
            h = FakeHerdr(quoted + self.hook_screen("rm -rf /w/demo_ws/src/vendor", "確認刪除範圍"))

            def herdr(*args):
                result = h(*args)
                if args == ("pane", "send-keys", "p9", "esc"):
                    h.screen = quoted + cancelled
                return result

            result = approvals.handle(self.pol, "builder", "claude", "i7-codex-builder",
                                      CTX, CWD, herdr, self.audit)
            self.assertEqual(result["action"], "rejected")
            self.assertEqual(h.keys(), [("p9", "esc")])
            sent = [c[3] for c in h.calls if c[:2] == ("agent", "prompt")]
            self.assertEqual(len(sent), 1)
            self.assertIn("確認刪除範圍", sent[0])

    def test_allowed_codex_command_sends_y_and_logs(self):
        res, h = self.run_handle(CODEX_SCREEN.format(cmd="python3 -m unittest discover -s tests -p test_a.py"))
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
        for scr, kind in ((CODEX_SCREEN.format(cmd="python3 -m unittest discover -s tests -p test_a.py"), "codex"),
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

    def test_section_has_summary(self):
        s = approvals.audit_section(self.write(self.E))
        self.assertTrue(s.startswith("## 核准紀錄"))
        self.assertIn("共 3 次：批准 1、拒絕 1、上報 1", s)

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
        cases = ((CODEX_SCREEN.format(cmd="python3 -m unittest discover -s tests -p test_a.py"), 0),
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
