"""引導式問答只接受使用者（#252）：HERDR_TRACKS_AGENT=1 的環境拒絕互動答題並說明；沒有旗標、環境變數或管線可以帶入答案；
真實 TTY（pty）端到端：答題、驗證失敗重問、跳過、重跑冪等、agent 環境被拒。"""
import io
import json
import os
import pty
import select
import subprocess
import sys
import time
import unittest

from init_helpers import WsCase, init, snapshot

import guided

TOOL = os.path.join(os.path.dirname(__file__), "run_with_demo.py")


class FakeTTY(io.StringIO):
    reads = 0

    def isatty(self):
        return True

    def readline(self, *a):
        FakeTTY.reads += 1
        return super().readline(*a)


def nonempty(v):
    if not v.strip():
        raise ValueError("空")
    return v.strip()


class AgentRefusalTest(WsCase):
    def items(self):
        return [guided.question_item("one", 1, [guided.Question("qa", "key_a", "問題甲", "說明甲", nonempty, default="d")], "要嗎？")]

    def test_agent_env_refuses_even_with_a_tty_and_reads_nothing(self):
        before = snapshot(self.tmp)
        for val in ("1", "true", "yes"):
            FakeTTY.reads = 0
            with self.assertRaises(guided.AgentRefused) as cm:
                guided.session(self.ws, FakeTTY("abc\ny\n"), io.StringIO(), home=self.home, items=self.items(),
                               env={"HERDR_TRACKS_AGENT": val})
            msg = str(cm.exception)
            for needle in ("HERDR_TRACKS_AGENT", "agent", "user", "guided.py --ws"):
                self.assertIn(needle, msg)
            self.assertEqual(FakeTTY.reads, 0)
        self.assertEqual(snapshot(self.tmp), before)

    def test_unset_zero_or_empty_agent_env_is_not_an_agent(self):
        for env in ({}, {"HERDR_TRACKS_AGENT": ""}, {"HERDR_TRACKS_AGENT": "0"}):
            res = guided.session(self.ws, FakeTTY("abc\ny\n"), io.StringIO(), home=self.home, items=self.items(), env=env)
            self.assertEqual(len(res["written"]), 1, env)
            os.remove(guided.settings_path(self.ws, "key_a"))

    def test_session_defaults_to_the_real_environment(self):
        old = os.environ.get("HERDR_TRACKS_AGENT")
        os.environ["HERDR_TRACKS_AGENT"] = "1"
        self.addCleanup(lambda: os.environ.__setitem__("HERDR_TRACKS_AGENT", old) if old is not None
                        else os.environ.pop("HERDR_TRACKS_AGENT", None))
        with self.assertRaises(guided.AgentRefused):
            guided.session(self.ws, FakeTTY("abc\ny\n"), io.StringIO(), home=self.home, items=self.items())


def run_pty(args, text, env=None, timeout=30):
    """在真實 pty 內執行 guided.py：stdin 與 stdout 都是 TTY；輸入一次寫入（tty 緩衝）。回傳 (結束碼, 輸出)。"""
    e = {k: v for k, v in os.environ.items() if k != "HERDR_TRACKS_AGENT"}
    e.update(env or {})
    master, slave = pty.openpty()
    p = subprocess.Popen([sys.executable, "-I", TOOL, "guided", *args], stdin=slave, stdout=slave, stderr=slave, env=e, close_fds=True)
    os.close(slave)
    os.write(master, text.encode())
    out, end = b"", time.time() + timeout
    while time.time() < end:
        if select.select([master], [], [], 0.2)[0]:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
        elif p.poll() is not None:
            break
    os.close(master)
    p.wait(timeout=10)
    return p.returncode, out.decode("utf-8", "replace")


class PtyEndToEndTest(WsCase):
    def args(self, *extra):
        return ["--ws", self.ws, "--home", self.home, "--only", "guided-demo", *extra]

    def value(self):
        with open(guided.settings_path(self.ws, "demo_label")) as f:
            return json.load(f)["value"]

    def test_user_answers_at_a_real_tty_and_the_answer_lands_under_ws(self):
        rc, out = run_pty(self.args(), "my-ws\ny\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.value(), "my-ws")
        path = os.path.join(self.ws, ".herdr-tracks", "settings", "demo_label.json")
        self.assertTrue(os.path.exists(path))
        for needle in ("替這個工作區取一個短標籤", "Default: demo", path):
            self.assertIn(needle, out)

    def test_invalid_then_valid_default_skip_and_idempotent_rerun(self):
        rc, out = run_pty(self.args(), "Bad Label!\n\ny\n")     # 先錯、再 Enter 採用預設、同意
        self.assertEqual(rc, 0, out)
        self.assertIn("Invalid format", out)
        self.assertEqual(self.value(), "demo")
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "")                       # 重跑：沒有題目、沒有變更
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_skip_exits_3_and_writes_nothing(self):
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "/skip\n")
        self.assertEqual(rc, 3, out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_agent_env_at_a_real_tty_is_refused_with_exit_2_and_explanation(self):
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "my-ws\ny\n", env={"HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(rc, 2, out)
        self.assertIn("HERDR_TRACKS_AGENT", out)
        self.assertEqual(snapshot(self.tmp), before)


class BypassTest(WsCase):
    def go(self, *args, env=None, stdin=""):
        e = {k: v for k, v in os.environ.items() if k != "HERDR_TRACKS_AGENT"}
        e.update(env or {})
        return subprocess.run([sys.executable, "-I", TOOL, "guided", "--ws", self.ws, "--home", self.home, *args],
                              input=stdin, capture_output=True, text=True, env=e)

    def test_no_flag_can_carry_an_answer_a_default_or_consent(self):
        before = snapshot(self.tmp)
        for extra in (["--answer", "x"], ["--default", "x"], ["--yes"], ["--set", "demo_label=x"], ["-y"],
                      ["--demo-label", "x"]):
            p = self.go(*extra)
            self.assertEqual(p.returncode, 2, (extra, p.stdout, p.stderr))
            self.assertEqual(snapshot(self.tmp), before, extra)

    def test_agent_env_without_tty_only_lists_questions_for_the_user(self):
        before = snapshot(self.tmp)
        p = self.go("--json", env={"HERDR_TRACKS_AGENT": "1"}, stdin="demo\ny\n")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertEqual([r["id"] for r in json.loads(p.stdout)["pending"]], ["issue-lint-since", "demo-label"])
        self.assertEqual(snapshot(self.tmp), before)


if __name__ == "__main__":
    unittest.main()
