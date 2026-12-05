"""shell 就緒才啟動 agent（#361）：初始化指令末尾印唯一標記，畫面出現標記才 agent start；逾時關閉 pane 並回報。
lead_run 在 herdr_drive 輸出不是 JSON 時附上（遮蔽後的）stderr 尾端。以假 herdr／假 subprocess 驅動，虛擬時鐘模擬 shell 延遲就緒。"""
import io
import json
import os
import re
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import herdr_drive as hd  # noqa: E402
import lead_run  # noqa: E402

READY_AT = 10.0   # 模擬高負載：shell 10 秒後才就緒


class SlowShellHerdr:
    """虛擬時鐘的假 herdr：pane run 送出的文字立刻回顯在畫面上（tty 回顯）；shell 在 READY_AT 才就緒、執行指令並輸出。
    wait-output 依畫面內容判定，逾時就推進時鐘並回錯（同真實 herdr 結束碼非 0）。"""

    def __init__(self, ready_at=READY_AT, executes=True):
        self.now, self.ready_at, self.executes = 0.0, ready_at, executes
        self.calls, self.typed = [], []   # typed: (送出時間, 指令文字)

    def sleep(self, s):
        self.now += s

    def screen(self, at):
        out = [cmd for _, cmd in self.typed]
        if at >= self.ready_at:
            out.insert(0, "~ > ")   # 提示字元
            if self.executes:
                out += [self.printed(cmd) for _, cmd in self.typed]
        return "\n".join(out)

    @staticmethod
    def printed(cmd):
        """模擬 shell 執行初始化指令後的輸出（只認 printf／PowerShell 字串相加兩種標記寫法）。"""
        m = re.search(r"printf '%s%s\\n' (\S+) (\S+)$", cmd)
        if m:
            return m.group(1) + m.group(2)
        m = re.search(r"echo \('([^']*)'\+'([^']*)'\)$", cmd)
        return m.group(1) + m.group(2) if m else ""

    def __call__(self, *args, check=True):
        self.calls.append((self.now, args))
        if args[:2] == ("pane", "run"):
            self.typed.append((self.now, args[3]))
            return {}
        if args[:2] == ("pane", "wait-output"):
            ms = int(args[args.index("--timeout") + 1])
            if "--match" in args:
                hit = lambda t: args[args.index("--match") + 1] in self.screen(t)
            else:
                rx = re.compile(args[args.index("--regex") + 1])
                hit = lambda t: bool(rx.search(self.screen(t)))
            end = self.now + ms / 1000
            for t in (self.now, self.ready_at):
                if t <= end and t >= self.now and hit(t):
                    self.now = t
                    return {"result": {"matched": True}}
            self.now = end
            if check:
                raise RuntimeError("herdr pane wait-output 失敗：timed out waiting for output match")
            return {"error": "timed out waiting for output match"}
        if args[:2] == ("pane", "split"):
            return {"result": {"pane": {"pane_id": "pN"}}}
        return {}

    def times(self, *prefix):
        return [t for t, a in self.calls if a[:len(prefix)] == prefix]


def drive_args(**kw):
    a = types.SimpleNamespace(name="i7-claude-tester", kind="claude", use_pane=None, tab=None, split_in="pA", gh_user="u",
                              cwd="/w", workspace="w1", model=None, effort=None, box="/box", research=False)
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def run_ensure(fake, a=None, machine=None):
    with mock.patch.object(hd, "agent_status", return_value=None), \
            mock.patch.object(hd, "herdr", side_effect=fake), \
            mock.patch.object(hd, "MACHINE", machine), \
            mock.patch.object(hd, "pick_pane", return_value=("pA", "down")), \
            mock.patch.object(hd.time, "sleep", side_effect=fake.sleep):
        hd.ensure_agent(a or drive_args())


class ShellReadyTest(unittest.TestCase):
    def test_start_waits_for_marker_after_slow_shell(self):
        fake = SlowShellHerdr()
        run_ensure(fake)
        starts = fake.times("agent", "start")
        self.assertEqual(len(starts), 1)
        self.assertGreaterEqual(starts[0], READY_AT, "shell 尚未就緒就送出 agent start")

    def test_start_waits_on_remote_powershell_too(self):
        fake = SlowShellHerdr()
        run_ensure(fake, machine="m1")
        self.assertGreaterEqual(fake.times("agent", "start")[0], READY_AT)

    def test_init_command_is_single_line_and_marker_not_literal(self):
        for remote in (False, True):
            c = hd.pane_init_cmd("u", "/w", remote=remote, marker="HTRDY_abc123")
            self.assertNotIn("\n", c)
            self.assertNotIn("HTRDY_abc123", c)   # 回顯的指令本身不能就符合標記
            self.assertEqual(SlowShellHerdr.printed(c), "HTRDY_abc123")

    def test_marker_is_fresh_per_launch(self):
        self.assertNotEqual(hd.ready_marker(), hd.ready_marker())

    def test_marker_never_appears_closes_pane_and_never_starts(self):
        fake = SlowShellHerdr(executes=False)
        with self.assertRaises(hd.ShellNotReady):
            run_ensure(fake)
        self.assertEqual(fake.times("agent", "start"), [])
        self.assertTrue([a for _, a in fake.calls if a[:3] == ("pane", "close", "pN")], fake.calls)

    def test_user_supplied_pane_is_not_closed(self):
        fake = SlowShellHerdr(executes=False)
        with self.assertRaises(hd.ShellNotReady):
            run_ensure(fake, drive_args(use_pane="pU", split_in=None))
        self.assertFalse([a for _, a in fake.calls if a[:2] == ("pane", "close")])

    def test_main_emits_json_failure_on_shell_not_ready(self):
        with tempfile.TemporaryDirectory() as d:
            task, schema = os.path.join(d, "t.md"), os.path.join(d, "s.json")
            for f, body in ((task, "t"), (schema, "{}")):
                with open(f, "w") as fh:
                    fh.write(body)
            argv = ["x", "--name", "n", "--task-file", task, "--schema-file", schema,
                    "--use-pane", "p", "--gh-user", "u", "--cwd", d, "--box", os.path.join(d, "box")]
            out = io.StringIO()
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(hd, "ensure_agent", side_effect=hd.ShellNotReady("shell 未就緒")), \
                    redirect_stdout(out), self.assertRaises(SystemExit) as cm:
                hd.main()
        self.assertEqual(cm.exception.code, 4)
        r = json.loads(out.getvalue())
        self.assertEqual(r["status"], "failed")
        self.assertIn("shell 未就緒", r["error"])


class DriveStderrTest(unittest.TestCase):
    TOKEN = "gh" + "p_" + "A" * 36

    def test_default_drive_returns_stderr(self):
        p = types.SimpleNamespace(returncode=1, stdout="", stderr="Traceback\nRuntimeError: boom\n")
        with mock.patch.object(lead_run.subprocess, "run", return_value=p):
            res = lead_run._default_drive(["x"])
        self.assertEqual(res[:2], (1, ""))
        self.assertIn("RuntimeError: boom", res[2])

    def test_non_json_failure_carries_redacted_stderr_tail(self):
        err = "\n".join([f"line{i}" for i in range(30)] + [f"GH_TOKEN={self.TOKEN}", "RuntimeError: timed out waiting for agent startup"])
        with self.assertRaises(lead_run.DriveFailed) as cm:
            lead_run.Runner.parse_drive(1, "", err)
        msg = str(cm.exception)
        self.assertIn("結束碼 1", msg)
        self.assertIn("timed out waiting for agent startup", msg)
        self.assertNotIn(self.TOKEN, msg)
        self.assertNotIn("line0\n", msg)   # 只附尾端數行

    def test_two_tuple_drive_still_supported(self):
        with self.assertRaises(lead_run.DriveFailed) as cm:
            lead_run.Runner.parse_drive(1, "not json")
        self.assertIn("不是 JSON", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
