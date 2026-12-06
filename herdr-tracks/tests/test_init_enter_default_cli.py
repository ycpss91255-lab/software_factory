"""Enter 預設的 CLI 與真 pty 端到端（#290）：真 TTY 的 Enter 採 y、n、s、亂打重問、最終確認 Enter、高風險 Enter 被拒；
agent 環境與非 TTY 仍被拒；--apply --yes 規則不變。以子行程執行 run_with_enter_demo.py（內建程式沒有注入入口）。
預設流程改為一次確認（#400）後，逐項流程的測試先輸入 e（ITEMWISE）進入逐項流程，斷言不變。"""
import os
import pty
import select
import subprocess
import sys
import time
import unittest

from init_helpers import WsCase, snapshot

TOOL = os.path.join(os.path.dirname(__file__), "run_with_enter_demo.py")
ITEMWISE = "e\n"        # 一次確認畫面（#400）輸入 e 進入逐項流程


def env_with(extra=None):
    e = {k: v for k, v in os.environ.items() if k != "HERDR_TRACKS_AGENT"}
    e.update(extra or {})
    return e


def run_pty(args, text, env=None, timeout=30):
    """在真實 pty 內執行：stdin 與 stdout 都是 TTY；輸入一次寫入（tty 緩衝）。回傳 (結束碼, 輸出)。"""
    master, slave = pty.openpty()
    p = subprocess.Popen([sys.executable, "-I", TOOL, *args], stdin=slave, stdout=slave, stderr=slave,
                         env=env_with(env), close_fds=True)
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


class Base(WsCase):
    def args(self, *only):
        a = ["--ws", self.ws, "--home", self.home]
        for o in only or ("enter-plain",):
            a += ["--only", o]
        return a

    def has(self, name):
        return os.path.exists(os.path.join(self.ws, ".herdr-tracks", name))


class PtyTest(Base):
    def test_enter_takes_y_for_the_item_and_for_the_final_confirmation(self):
        rc, out = run_pty(self.args(), ITEMWISE + "\n\n")
        self.assertEqual(rc, 0, out)
        self.assertIn("[Y/n/s]", out)
        self.assertIn("[Y/n]", out)
        self.assertTrue(self.has("enter_plain.txt"))

    def test_n_and_s_leave_it_missing_with_exit_3_and_garbage_is_asked_again(self):
        for ans in ("n\n", "s\n"):
            rc, out = run_pty(self.args(), ITEMWISE + ans)
            self.assertEqual(rc, 3, out)
            self.assertFalse(self.has("enter_plain.txt"))
        rc, out = run_pty(self.args(), ITEMWISE + "maybe\n\n\n")
        self.assertEqual(rc, 0, out)
        self.assertIn("Please enter y, n or s", out)
        self.assertTrue(self.has("enter_plain.txt"))

    def test_garbage_or_n_at_the_final_confirmation_writes_nothing(self):
        before = snapshot(self.tmp)
        for ans in ("n\n", "maybe\n"):
            rc, out = run_pty(self.args(), "\n" + ans)
            self.assertEqual(rc, 3, out)
            self.assertEqual(snapshot(self.tmp), before)

    def test_high_risk_items_refuse_enter_and_y_for_the_phrase_but_a_typed_phrase_works(self):
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args("enter-risky"), "\n\ny\n\n/skip\n")
        self.assertEqual(rc, 3, out)
        self.assertNotIn("press Enter to use it", out)
        self.assertEqual(snapshot(self.tmp), before)
        rc, out = run_pty(self.args("enter-hard"), "\n\ns\n")           # Enter 被拒重問，最後跳過；不寫入
        self.assertEqual(rc, 3, out)
        self.assertFalse(self.has("enter_hard.txt"))
        rc, out = run_pty(self.args("enter-risky"), "i-agree\n" + ITEMWISE + "i-agree\n\n")
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.exists(os.path.join(self.ws, ".herdr-tracks", "settings", "risky_consent.json")))

    def test_agent_env_at_a_real_tty_is_still_refused_even_with_enter(self):
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "\n\n", env={"HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(rc, 2, out)
        self.assertEqual(snapshot(self.tmp), before)


class NoTtyTest(Base):
    def go(self, *extra, stdin="", env=None):
        return subprocess.run([sys.executable, "-I", TOOL, *self.args(), *extra], input=stdin, capture_output=True, text=True,
                              env=env_with(env))

    def test_enter_never_consents_without_a_tty(self):
        before = snapshot(self.tmp)
        p = self.go(stdin="\n\n\n")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertEqual(snapshot(self.tmp), before)

    def test_apply_yes_rules_are_unchanged(self):
        self.assertEqual(self.go("--apply", env={"HERDR_TRACKS_AGENT": ""}).returncode, 2)
        self.assertEqual(self.go("--apply", "--yes", env={"HERDR_TRACKS_AGENT": "1"}).returncode, 2)
        self.assertEqual(self.go("--apply", "--yes", env={"HERDR_TRACKS_AGENT": ""}).returncode, 0)


if __name__ == "__main__":
    unittest.main()
