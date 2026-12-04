"""issue team 版面只能經 team_layout.py 建立（#271）：政策擋下 agent 直接 `herdr pane split`／`tab create`（相關 #254、#253）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/worktree/7/x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "issue": "7",
       "herdr_ids": ["w4:tH", "w4:pA"]}
CWD = CTX["worktree"]
ROLES = ("lead", "builder", "tester", "reviewer", "researcher", "supervisor", "admin", "coordinator")


class TeamLayoutPolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return policy.decide_command(self.pol, role, cmd, CTX, CWD)

    def test_direct_pane_split_denied_for_every_role(self):
        for role in ROLES:
            v, why = self.d("herdr pane split --pane w1:p1 --direction down --no-focus", role)
            self.assertEqual(v, "deny", role)
            self.assertIn("team_layout", why)

    def test_direct_tab_create_denied_for_every_role(self):
        for role in ROLES:
            v, why = self.d("herdr tab create --label i7 --no-focus", role)
            self.assertEqual(v, "deny", role)
            self.assertIn("team_layout", why)

    def test_bypass_spellings_still_denied(self):
        for cmd in ("herdr  pane   split --pane p1 --direction right",
                    "herdr --machine Win pane split --pane p1 --direction down",
                    "herdr --machine Win tab create --label i7",
                    "HERDR_X=1 herdr pane split --pane p1 --direction down",
                    "cd /w && herdr pane split --pane p1 --direction down",
                    "herdr 'pane' split --pane p1 --direction down",
                    'herdr "tab" create --label i7',
                    "echo hi | herdr pane split --pane p1 --direction down",
                    "herdr --session s pane split --pane p1 --direction down"):
            for role in ("builder", "lead"):
                self.assertEqual(self.d(cmd, role)[0], "deny", (role, cmd))

    def test_team_layout_script_allowed(self):
        for cmd in ("python3 -I herdr-tracks/tools/team_layout.py ensure --tab i7 --role tester --box /w/demo_ws/.box",
                    "python3 -I /x/herdr-tracks/tools/team_layout.py retire --tab i7 --role tester --box /w/demo_ws/.box",
                    "python3 -I herdr-tracks/tools/team_layout.py ensure --tab i7 --role builder --box /b --machine Win"):
            for role in ("lead", "builder"):
                self.assertEqual(self.d(cmd, role)[0], "allow", (role, cmd))

    def test_read_only_herdr_commands_not_newly_denied(self):
        for cmd in ("herdr pane list", "herdr tab list", "herdr agent list", "herdr pane layout --pane w4:pA",
                    "herdr pane read w4:pA --source visible"):
            self.assertNotEqual(self.d(cmd, "lead")[0], "deny", cmd)


if __name__ == "__main__":
    unittest.main()
