"""herdr 指令只限自己 issue 的 tab／pane／agent（#254）：以 HERDR_TRACKS_ISSUE 約定（ctx["issue"]）判定，
自己的 pane id 由 ctx["herdr_ids"] 提供（hook 取自 HERDR_TAB_ID、HERDR_PANE_ID）。他人的 tab、伺服器級指令與換寫法都擋。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

BASE = {"worktree": "/w/demo_ws/.worktree/feat-254-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
CTX = {**BASE, "issue": "254", "herdr_ids": ["w4:tH", "w4:pA"]}
SCOPED = ("lead", "builder", "tester", "reviewer", "researcher", "supervisor")
OWN = [
    "herdr tab list", "herdr pane list", "herdr agent list", "herdr pane current",
    "herdr tab get w4:tH", "herdr pane read w4:pA", "herdr pane read w4:pA --lines 40",
    "herdr agent read i254-claude-builder", "herdr agent wait i254-codex-builder --state idle",
    "herdr agent prompt i254-claude-lead 'next step'", "herdr tab close i254", "herdr tab rename w4:tH i254",
    "herdr tab create --workspace w4 --cwd /w/demo_ws/.worktree/feat-254-x --label i254 --no-focus",
    "herdr pane run w4:pA 'echo hi'", "herdr pane split --pane w4:pA --direction right --no-focus",
]
FOREIGN = [
    "herdr tab close i31", "herdr tab close w4:t8", "herdr tab get w4:t3", "herdr pane read w4:t8", "herdr pane close w4:pZ",
    "herdr agent prompt i31-claude-lead hello", "herdr agent read i2540-claude-builder", "herdr agent read i25-x",
    "herdr agent wait i11-codex-builder", "herdr pane run w4:pZ 'rm -x'", "herdr pane list --tab w4:t8",
    "herdr pane read w4:pA w4:t8", "herdr tab create --label i31 --no-focus", "herdr tab rename w4:tH i31",
]
NO_TARGET = ["herdr tab close", "herdr pane close", "herdr pane run 'echo hi'", "herdr agent prompt", "herdr tab create"]
SERVER_LEVEL = ["herdr", "herdr server stop", "herdr workspace close w4", "herdr workspace list", "herdr session attach x",
                "herdr update", "herdr config reset-keys", "herdr machine list", "herdr api tab.list", "herdr channel set stable",
                "herdr worktree list", "herdr notification list", "herdr integration list", "herdr completion zsh"]
REWRITTEN = [
    'herdr "tab" close i31', "herdr 'tab' close w4:t8", "herdr   tab   close   i31", "herdr\ttab\tclose i31",
    "HERDR_X=1 herdr tab close i31", "env A=1 herdr tab close i31", "cd /w/demo_ws/.worktree/feat-254-x && herdr tab close i31",
    "git status; herdr tab close i31", "bash -c 'herdr tab close i31'", "herdr --machine m tab close i254",
    "herdr --session other tab close i254", "herdr tab close i254 i31", "herdr tab close 'i31'",
]
NOT_ALLOWED = ["/home/u/.local/bin/herdr tab close i31", "$HERDR_BIN_PATH tab close i31", "command herdr tab close i31",
               "'herdr' tab close i31", "sh -c \"$(echo herdr) tab close i31\""]


class HerdrScopeTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder", ctx=CTX):
        return policy.decide_command(self.pol, role, cmd, ctx, ctx["worktree"])

    def test_own_issue_commands_allowed_for_every_scoped_role(self):
        for role in SCOPED:
            for cmd in OWN:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "allow")

    def test_other_issue_tabs_panes_agents_denied_with_reason(self):
        for role in SCOPED:
            for cmd in FOREIGN:
                v, why = self.d(cmd, role)
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(v, "deny")
                    self.assertIn("HERDR_TRACKS_ISSUE", why)

    def test_mutating_without_own_target_denied(self):
        for cmd in NO_TARGET:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd)[0], "deny")

    def test_server_and_workspace_level_commands_denied_for_scoped_roles(self):
        for role in SCOPED:
            for cmd in SERVER_LEVEL:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_rewritten_forms_cannot_reach_other_issues(self):
        for cmd in REWRITTEN:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd)[0], "deny")

    def test_unrecognised_launchers_never_allowed(self):
        for cmd in NOT_ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.d(cmd)[0], "allow")

    def test_missing_issue_convention_fails_closed(self):
        for ctx in (BASE, {**BASE, "issue": ""}, {**BASE, "issue": "abc"}, {**BASE, "issue": None}):
            for cmd in ("herdr tab list", "herdr tab close i254", "herdr pane read w4:pA"):
                with self.subTest(issue=ctx.get("issue"), cmd=cmd):
                    self.assertEqual(self.d(cmd, ctx=ctx)[0], "deny")

    def test_coordinator_and_admin_manage_every_issue_but_never_send_keys(self):
        for role in ("coordinator", "admin"):
            for cmd in ("herdr tab close i31", "herdr tab list", "herdr workspace list", "herdr agent prompt i31-claude-lead x"):
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role, ctx=BASE)[0], "allow")
            with self.subTest(role=role, cmd="send-keys"):
                self.assertEqual(self.d("herdr pane send-keys w4:pA Enter", role)[0], "deny")

    def test_send_keys_still_denied_for_own_pane(self):
        for role in SCOPED:
            self.assertEqual(self.d("herdr pane send-keys w4:pA Enter", role)[0], "deny")
            self.assertEqual(self.d("herdr agent send-keys i254-claude-lead y", role)[0], "deny")

    def test_approvals_tool_unaffected(self):
        cmd = "python3 -I herdr-tracks/tools/approvals.py handle --issue 254"
        self.assertEqual(self.d(cmd, "lead")[0], "allow")


if __name__ == "__main__":
    unittest.main()
