"""init.py 命令列的同意來源（#275）：同意只能來自終端機。
- 有 TTY（stdin 與 stdout 皆是）且非 agent 環境：不帶旗標進入互動模式（真 pty 端到端）
- 無 TTY：只 dry-run 並列待回答清單，結束碼 3，管線輸入被忽略
- --apply／--yes 只保留給非互動腳本：HERDR_TRACKS_AGENT 下一律結束碼 2（附原因與正確做法），旗標縮寫也不能繞過
以子行程執行 run_with_demo.py init（注入示範項目 guided-demo；內建程式沒有注入入口）。
預設流程改為一次確認（#400）後，逐項流程的 pty 測試先以 ITEMWISE（Enter 採用示範題建議值、再輸入 e）進入逐項流程，斷言不變。"""
import json
import os
import pty
import select
import subprocess
import sys
import time
import unittest

from init_helpers import WsCase, snapshot

TOOL = os.path.join(os.path.dirname(__file__), "run_with_demo.py")
ITEMWISE = "\ne\n"      # 一次確認畫面（#400）：Enter 採用建議值，e 進入逐項流程


def env_with(extra=None):
    e = {k: v for k, v in os.environ.items() if k != "HERDR_TRACKS_AGENT"}
    e.update(extra or {})
    return e


def run_pty(args, text, env=None, timeout=30):
    """在真實 pty 內執行 init.py：stdin 與 stdout 都是 TTY；輸入一次寫入（tty 緩衝）。回傳 (結束碼, 輸出)。"""
    master, slave = pty.openpty()
    p = subprocess.Popen([sys.executable, "-I", TOOL, "init", *args], stdin=slave, stdout=slave, stderr=slave,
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
    def args(self, *extra):
        return ["--ws", self.ws, "--home", self.home, "--only", "trust", "--only", "guided-demo", *extra]

    def go(self, *extra, expect=None, stdin="", env=None):
        p = subprocess.run([sys.executable, "-I", TOOL, "init", *self.args(*extra)], input=stdin,
                           capture_output=True, text=True, env=env_with(env))
        if expect is not None:
            self.assertEqual(p.returncode, expect, p.stdout + p.stderr)
        return p


class AgentFlagRefusalTest(Base):
    def test_agent_env_refuses_apply_yes_with_reason_and_correct_way_and_writes_nothing(self):
        before = snapshot(self.tmp)
        for val in ("1", "true", "yes"):
            p = self.go("--apply", "--yes", expect=2, env={"HERDR_TRACKS_AGENT": val})
            out = p.stdout + p.stderr
            for needle in ("HERDR_TRACKS_AGENT", "user", "terminal", "init.py --ws"):
                self.assertIn(needle, out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_agent_env_refuses_each_flag_alone_too(self):
        before = snapshot(self.tmp)
        self.go("--apply", expect=2, env={"HERDR_TRACKS_AGENT": "1"})
        self.go("--yes", expect=2, env={"HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(snapshot(self.tmp), before)

    def test_flag_abbreviations_cannot_bypass_the_refusal_or_the_policy_text(self):
        before = snapshot(self.tmp)
        for flags in (["--app", "--ye"], ["--appl", "--yes"], ["--apply", "--y"]):
            p = self.go(*flags, env={"HERDR_TRACKS_AGENT": "1"})
            self.assertEqual(p.returncode, 2, flags)
        for flags in (["--app", "--ye"], ["--apply", "--y"]):
            self.assertEqual(self.go(*flags).returncode, 2, flags)         # 縮寫一律不認得，連非 agent 也一樣
        self.assertEqual(snapshot(self.tmp), before)

    def test_agent_env_unset_zero_or_false_is_not_an_agent_so_scripts_still_work(self):
        for val in ("0", "false", ""):
            self.go("--apply", "--yes", expect=0, env={"HERDR_TRACKS_AGENT": val})
            self.assertTrue(os.path.exists(os.path.join(self.ws, ".herdr-tracks", "init.json")), val)
            os.remove(os.path.join(self.ws, ".herdr-tracks", "init.json"))

    def test_agent_may_still_dry_run_and_read_help(self):
        before = snapshot(self.tmp)
        self.go(expect=3, env={"HERDR_TRACKS_AGENT": "1"})
        p = subprocess.run([sys.executable, "-I", TOOL, "init", "--help"], capture_output=True, text=True,
                           env=env_with({"HERDR_TRACKS_AGENT": "1"}))
        self.assertEqual(p.returncode, 0)
        self.assertIn("interactive", p.stdout)
        self.assertEqual(snapshot(self.tmp), before)


class NoTtyTest(Base):
    def test_without_a_tty_it_only_dry_runs_lists_pending_and_exits_3(self):
        before = snapshot(self.tmp)
        p = self.go(expect=3)
        self.assertEqual(snapshot(self.tmp), before)
        for needle in ("dry-run", "trust", "guided-demo", "替這個工作區取一個短標籤", "terminal", "init.py --ws"):
            self.assertIn(needle, p.stdout)

    def test_json_lists_pending_with_exit_code(self):
        d = json.loads(self.go("--json", expect=3).stdout)
        self.assertEqual(d["exit_code"], 3)
        self.assertEqual([r["id"] for r in d["pending"]], ["demo-label"])
        self.assertIn("init.py", d["answer_with"])
        self.assertFalse(d["applied"])

    def test_piped_answers_are_ignored(self):
        before = snapshot(self.tmp)
        self.go(expect=3, stdin="y\nmy-ws\ny\n")
        self.assertEqual(snapshot(self.tmp), before)
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".herdr-tracks")))

    def test_nothing_missing_exits_0(self):
        self.go("--apply", "--yes", "--only", "trust", expect=0)
        self.assertEqual(subprocess.run([sys.executable, "-I", TOOL, "init", "--ws", self.ws, "--home", self.home,
                                         "--only", "trust"], capture_output=True, text=True, env=env_with()).returncode, 0)

    def test_tty_stdin_but_piped_stdout_is_not_interactive(self):
        master, slave = pty.openpty()
        before = snapshot(self.tmp)
        p = subprocess.run([sys.executable, "-I", TOOL, "init", *self.args()], stdin=slave, capture_output=True, text=True,
                           env=env_with(), timeout=30)
        os.close(master)
        os.close(slave)
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertEqual(snapshot(self.tmp), before)


class PtyEndToEndTest(Base):
    def marker(self):
        with open(os.path.join(self.ws, ".herdr-tracks", "init.json"), encoding="utf-8") as f:
            return json.load(f)["items"]

    def test_user_answers_at_a_real_tty_previews_and_consents(self):
        rc, out = run_pty(self.args(), ITEMWISE + "y\nmy-ws\ny\n")
        self.assertEqual(rc, 0, out)
        for needle in ("trust", "替這個工作區取一個短標籤", "Will write", "Write these changes?"):
            self.assertIn(needle, out)
        with open(os.path.join(self.ws, ".herdr-tracks", "settings", "demo_label.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["value"], "my-ws")
        self.assertEqual({k: v["state"] for k, v in self.marker().items()}, {"trust": "done", "guided-demo": "done"})
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "")                       # 重跑：不問、不變
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_skip_everything_exits_3_and_writes_nothing(self):
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "s\n/skip\n")
        self.assertEqual(rc, 3, out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_skipped_item_is_recorded_missing_and_does_not_block_the_other(self):
        rc, out = run_pty(self.args(), ITEMWISE + "s\nmy-ws\ny\n")
        self.assertEqual(rc, 3, out)
        self.assertEqual({k: v["state"] for k, v in self.marker().items()}, {"trust": "missing", "guided-demo": "done"})

    def test_declining_the_consent_at_the_end_writes_nothing(self):
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "y\nmy-ws\nn\n")
        self.assertEqual(rc, 3, out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_agent_env_at_a_real_tty_is_refused_with_exit_2(self):
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "y\nmy-ws\ny\n", env={"HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(rc, 2, out)
        self.assertIn("HERDR_TRACKS_AGENT", out)
        self.assertEqual(snapshot(self.tmp), before)


if __name__ == "__main__":
    unittest.main()
