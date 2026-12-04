"""agent 不得寫入 <ws>/.herdr-tracks/（#242）：issue_lint_since 等 init 寫入的設定只能經 init／引導式設定由使用者寫，
政策 deny agent 的寫入（路徑判定與寫入類指令），讀取與執行 init 工具不受影響。#254 政策矛盾修正尚未合併，這裡只補這條最小規則。"""
import os
import subprocess
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import policy  # noqa: E402

TOOL = os.path.join(os.path.dirname(__file__), "..", "shared", "policy.py")
CTX = {"worktree": "/w/demo_ws/worktree/7/x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "skill": "/w/skill", "config_dir": "/w/cfg"}
CWD = CTX["worktree"]
SETTING = "/w/demo_ws/.herdr-tracks/settings/issue_lint_since.json"
AGENT_ROLES = ("coordinator", "admin", "lead", "supervisor", "builder", "tester", "reviewer", "researcher")

WRITES = [
    f"echo 1 > {SETTING}",
    f"printf '{{\"key\":\"issue_lint_since\",\"value\":\"1\"}}' > {SETTING}",
    f"echo 1 >> {SETTING}",
    f"echo 1 | tee {SETTING}",
    f"cp /tmp/x.json {SETTING}",
    f"mv /tmp/x.json {SETTING}",
    f"touch {SETTING}",
    f"sed -i 's/242/1/' {SETTING}",
    f"rm {SETTING}",
    "rm -r /w/demo_ws/.herdr-tracks",
    "cat /tmp/x > .herdr-tracks/settings/issue_lint_since.json",
    "echo '{}' > /w/demo_ws/.herdr-tracks/init.json",
    "mkdir -p /w/demo_ws/.herdr-tracks/settings",
]
ALLOWED = [
    "cat /w/demo_ws/.herdr-tracks/init.json",
    "ls /w/demo_ws/.herdr-tracks",
    "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws",
    "python3 -I herdr-tracks/gates/body_lint.py issue body.md --issue 7 --ws /w/demo_ws",
    "git add herdr-tracks/init/init_items.py",
    "echo hello > /w/demo_ws/.box/notes.txt",   # 重新導向只能寫到 <ws>/.box（#303）
]


class PathTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def test_writes_under_the_init_dir_are_denied_with_a_reason(self):
        for p in (SETTING, "/w/demo_ws/.herdr-tracks/init.json", "/w/demo_ws/.herdr-tracks"):
            v, why = policy.decide_path(self.pol, p, "write", CTX)
            self.assertEqual(v, "deny", p)
            self.assertIn("init", why)

    def test_worktree_and_box_writes_are_still_allowed(self):
        self.assertEqual(policy.decide_path(self.pol, CWD + "/a.py", "write", CTX)[0], "allow")
        self.assertEqual(policy.decide_path(self.pol, "/w/demo_ws/.box/t.json", "write", CTX)[0], "allow")


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def test_write_commands_into_the_init_dir_are_denied_for_every_role(self):
        for role in AGENT_ROLES:
            for cmd in WRITES:
                v, why = policy.decide_command(self.pol, role, cmd, CTX, CWD)
                self.assertEqual(v, "deny", f"{role}: {cmd}")
                self.assertIn("guided.py", why, cmd)      # 原因附修正範例：請使用者自行執行引導式設定

    def test_reads_and_init_tools_are_not_blocked(self):
        for cmd in ALLOWED:
            v, why = policy.decide_command(self.pol, "builder", cmd, CTX, CWD)
            self.assertEqual(v, "allow", f"{cmd}: {why}")

    def test_cli_exit_code_2_with_reason_and_fix_example(self):
        p = subprocess.run([sys.executable, "-I", TOOL, "check-command", "--role", "builder", "--cwd", CWD, "--ws", CTX["ws"],
                            "--worktree", CTX["worktree"], f"echo 1 > {SETTING}"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("init", p.stderr)
        self.assertIn("guided.py", p.stderr)


if __name__ == "__main__":
    unittest.main()
