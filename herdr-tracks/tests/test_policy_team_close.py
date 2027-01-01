import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
import policy  # noqa: E402

POLICY_CLI = os.path.join(HERE, "..", "shared", "policy.py")
CTX = {"worktree": "/w/demo_ws/worktree/243/x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "issue": "243",
       "herdr_ids": ["w4:tH", "w4:pA"]}
SCOPED = ("lead", "builder", "tester", "reviewer", "researcher", "supervisor")
CLOSE_OWN = ["herdr tab close i243", "herdr tab close w4:tH", "herdr pane close w4:pA", "herdr pane close w4:pA w4:tH"]
CLOSE_BYPASS = ['herdr "tab" close i243', "herdr 'pane' close w4:pA", "herdr   tab   close   i243", "herdr\ttab\tclose i243",
                "env A=1 herdr pane close w4:pA", "bash -c 'herdr pane close w4:pA'", "git status; herdr tab close i243",
                "cd /w/demo_ws/worktree/243/x && herdr tab close i243"]
STILL_OK = ["herdr tab list", "herdr pane list", "herdr agent list", "herdr agent read i243-claude-builder",
            "herdr pane read w4:pA", "herdr agent prompt i243-claude-lead 'next https://github.com/org/repo/issues/243'", "herdr tab rename w4:tH i243"]


def check(cmd, role):
    p = subprocess.run([sys.executable, "-I", POLICY_CLI, "check-command", cmd, "--role", role, "--cwd", CTX["worktree"],
                        "--worktree", CTX["worktree"], "--box", CTX["box"], "--ws", CTX["ws"]],
                       capture_output=True, text=True)
    return p.returncode, p.stderr


class HerdrCloseTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role):
        return policy.decide_command(self.pol, role, cmd, CTX, CTX["worktree"])

    def test_scoped_roles_cannot_close_even_their_own_tab_or_pane(self):
        for role in SCOPED:
            for cmd in CLOSE_OWN + CLOSE_BYPASS:
                v, why = self.d(cmd, role)
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(v, "deny")

    def test_reason_names_the_automatic_path_and_the_abandon_fix(self):
        v, why = self.d("herdr pane close w4:pA", "builder")
        self.assertIn("lead", why)
        self.assertIn("--abandon", why)
        self.assertIn("整組關閉", why)

    def test_coordinator_and_admin_still_close(self):
        for role in ("coordinator", "admin"):
            for cmd in ("herdr tab close i243", "herdr pane close w4:pA", "herdr tab close i31"):
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "allow")

    def test_reading_and_prompting_are_not_blocked(self):
        for role in SCOPED:
            for cmd in STILL_OK:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "allow")


class GhContentPolicyTest(unittest.TestCase):
    def test_repo_before_action_preserves_content_restrictions(self):
        for kind in ("issue", "pr"):
            for action, reason in (("comment 5 --edit-last --body-file b.md", "留言"),
                                   ("comment 5 --delete-last --yes", "留言"),
                                   ("edit 5 --title changed", "標題")):
                for option in ("-R o/r", "--repo o/r", "--repo=o/r"):
                    with self.subTest(kind=kind, action=action, option=option):
                        cmd = f"GH_TOKEN=$(gh auth token --user a) gh {kind} {option} {action}"
                        rc, err = check(cmd, "builder")
                        self.assertEqual(rc, 2, err)
                        self.assertIn(reason, err)

    def test_repo_before_action_preserves_inline_body_restriction(self):
        for action in ("issue {}comment 5 --body x", "pr {}comment 5 --body x", "pr {}create --title t --body x"):
            for option in ("", "-R o/r ", "--repo o/r ", "--repo=o/r "):
                with self.subTest(action=action, option=option):
                    rc, err = check("GH_TOKEN=$(gh auth token --user a) gh " + action.format(option), "builder")
                    self.assertEqual(rc, 2, err)
                    self.assertIn("不得以行內", err)

    def test_repo_before_action_keeps_comment_and_label_edit_allowed(self):
        for kind in ("issue", "pr"):
            for action in ("comment 5 --body-file b.md", "edit 5 --add-label bug"):
                for option in ("", "-R o/r ", "--repo o/r ", "--repo=o/r "):
                    with self.subTest(kind=kind, action=action, option=option):
                        rc, err = check(f"GH_TOKEN=$(gh auth token --user a) gh {kind} {option}{action}", "builder")
                        self.assertEqual(rc, 0, err)

    def test_repo_before_action_keeps_read_commands_allowed(self):
        for role in ("builder", "coordinator", "admin"):
            for kind in ("issue", "pr"):
                for option in ("", "-R o/r ", "--repo o/r ", "--repo=o/r ", "-R o/close "):
                    for action in ("view 5", "list", "status"):
                        with self.subTest(role=role, kind=kind, option=option, action=action):
                            rc, err = check(f"GH_TOKEN=$(gh auth token --user a) gh {kind} {option}{action}", role)
                            self.assertEqual(rc, 0, err)


class GhCloseHookTest(unittest.TestCase):
    def test_repo_before_close_preserves_role_restriction(self):
        for role in (*SCOPED, "test_writer", "coordinator", "admin"):
            for kind in ("issue", "pr"):
                with self.subTest(role=role, kind=kind):
                    rc, err = check(f"GH_TOKEN=$(gh auth token --user a) gh {kind} -R o/r close 5", role)
                    self.assertEqual(rc, 0 if role == "admin" else 2, err)
                    if role != "admin":
                        self.assertIn("關閉", err)

    def test_long_repo_option_before_close_preserves_role_restriction(self):
        for role, expected in (("builder", 2), ("coordinator", 2), ("admin", 0)):
            for kind in ("issue", "pr"):
                for option in ("", "--repo o/r ", "--repo=o/r "):
                    with self.subTest(role=role, kind=kind, option=option):
                        rc, err = check(f"GH_TOKEN=$(gh auth token --user a) gh {kind} {option}close 5", role)
                        self.assertEqual(rc, expected, err)
                        if expected:
                            self.assertIn("只有 admin 可以關閉", err)

    def test_agents_closing_pr_or_issue_exit_2_with_reason_and_abandon_example(self):
        for role in ("lead", "builder", "coordinator"):
            for cmd in ("gh pr close 3", "gh issue close 5", "gh api repos/o/r/pulls/3 -f state=closed"):
                rc, err = check("GH_TOKEN=$(gh auth token --user a) " + cmd, role)
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(rc, 2)
                    self.assertIn("關閉", err)
                    self.assertIn("--abandon", err)
                    self.assertIn("lead_run.py", err)

    def test_admin_may_still_close_a_pr(self):
        self.assertEqual(check("GH_TOKEN=$(gh auth token --user a) gh pr close 3", "admin")[0], 0)


if __name__ == "__main__":
    unittest.main()
