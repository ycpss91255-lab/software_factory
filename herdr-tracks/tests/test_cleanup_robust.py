"""#161：cleanup 的刪除流程穩健化——每個外部指令有逾時、不讀 stdin、例外不中止、順序固定並記錄。"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import cleanup  # noqa: E402
from test_cleanup import agent, mkplan, tab  # noqa: E402


class RunTest(unittest.TestCase):
    def test_hanging_command_times_out_with_124(self):
        t0 = time.time()
        rc, out = cleanup._run(["sleep", "30"], timeout=1)
        self.assertLess(time.time() - t0, 10)
        self.assertEqual(rc, 124)
        self.assertIn("逾時", out)

    def test_command_cannot_wait_for_stdin(self):
        t0 = time.time()
        rc, out = cleanup._run(["sh", "-c", "read x; echo got:$x"], timeout=5)
        self.assertLess(time.time() - t0, 4)
        self.assertNotEqual(rc, 124)

    def test_missing_command_is_reported_not_raised(self):
        rc, out = cleanup._run(["no-such-command-xyz"], timeout=2)
        self.assertEqual(rc, 127)
        self.assertIn("找不到", out)

    def test_git_never_prompts(self):
        rc, out = cleanup._run(["sh", "-c", "echo $GIT_TERMINAL_PROMPT"], timeout=2)
        self.assertEqual(out.strip(), "0")


class OrderTest(unittest.TestCase):
    PLAN = dict(agents=[agent("i7-claude-lead", "w1:p2", "w1:t7")], tabs=[tab("w1:t7", "i7")],
                machine="win", ssh_target="u@h", remote_box="box", remote_worktree="ws/.worktree/feat-7")

    def test_worktree_then_remote_and_lead_tab_left_to_coordinator(self):
        p = mkplan(**self.PLAN)
        kinds = [i["kind"] for i in p["items"]]
        self.assertEqual(kinds, ["worktree", "remote_box", "remote_worktree"])   # lead 與 tab 留給 coordinator（#233）

    def test_exception_in_a_step_is_recorded_and_next_steps_run(self):
        # 用非 lead 的 agent 讓計畫含 tab 關閉（lead 所在的 tab 留給 coordinator，#233）
        p = mkplan(**dict(self.PLAN, agents=[agent("i7-claude-sup", "w1:p2", "w1:t7")]))
        calls = []

        def run(cmd):
            calls.append(cmd)
            if cmd[:3] == ["herdr", "--machine", "win"] and "close" in cmd:
                raise OSError("herdr 不見了")
            return 0, "ok"
        r = cleanup.execute(p, run, dry_run=False)
        st = {x["kind"]: x["status"] for x in r["results"]}
        self.assertEqual(st["tab"], "failed")
        self.assertIn("herdr 不見了", [x for x in r["results"] if x["kind"] == "tab"][0]["output"])
        self.assertEqual(st["worktree"], "done")
        self.assertEqual(st["remote_worktree"], "done")

    def test_timeout_step_is_listed_with_reason_in_comment(self):
        p = mkplan(**self.PLAN)

        def run(cmd):
            if cmd[0] == "bash":
                return 0, "警告：<ws>/.worktree/feat-7（feat/7-demo）已鎖定（busy），不刪除\n完成：刪除 0 個，保留 1 個"
            if cmd[0] == "ssh":
                return 124, "逾時（60 秒）：ssh"
            return 0, "ok"
        r = cleanup.execute(p, run, dry_run=False)
        text = cleanup.render_comment(7, 9, "abc123", r, "<ws>")
        self.assertIn("已鎖定", text)
        self.assertIn("逾時", text)
        self.assertIn("未清理的項目與原因", text)


if __name__ == "__main__":
    unittest.main()
