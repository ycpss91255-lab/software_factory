import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class CodexPolicyTest(unittest.TestCase):
    def test_allowed_status_leaves_approval_to_codex(self):
        result = self.guard("git status")
        self.assertEqual(result.returncode, 0, result.stderr)
        response = json.loads(result.stdout) if result.stdout.strip() else {}
        self.assertNotIn("permissionDecision", response.get("hookSpecificOutput", {}))

    def test_allowed_commands_emit_no_field_codex_rejects(self):
        for command in ("git status", "sha256sum herdr-tracks/VERSION"):
            with self.subTest(command=command):
                result = self.guard(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                response = json.loads(result.stdout) if result.stdout.strip() else {}
                fields = {*response, *response.get("hookSpecificOutput", {})}
                rejected = {"permissionDecision", "decision", "continue", "stopReason", "suppressOutput"}
                self.assertEqual(fields & rejected, set())

    def test_denied_and_escalated_commands_exit_with_reason(self):
        for command in ("git push --force origin x", "sudo ls"):
            with self.subTest(command=command):
                result = self.guard(command)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertTrue(result.stderr.strip())

    def test_without_role_skips_command_policy_but_keeps_edit_and_delete_bans(self):
        prefix = "GH_TOKEN=$(gh auth token --user example-agent) gh issue "
        for command in ("curl https://example.invalid", prefix + "view 790"):
            with self.subTest(command=command):
                result = self.guard(command, role=None)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "")
        for method in ("PATCH", "DELETE"):
            with self.subTest(method=method):
                command = f"GH_TOKEN=$(gh auth token --user example-agent) gh api -X {method} repos/org/project/issues/comments/1"
                result = self.guard(command, role=None)
                self.assertEqual(result.returncode, 2, result.stdout)

    def test_writer_cannot_touch_implementation(self):
        command = "touch herdr-tracks/use/herdr_drive.py"
        self.assertAllowed(self.guard(command, "builder"))
        self.assertAllowed(self.guard("touch herdr-tracks/tests/test_codex_policy_guard.py", "test_writer"))
        result = self.guard(command, "test_writer")
        self.assertEqual(result.returncode, 2, result.stdout)

    def test_comment_requires_matching_repo(self):
        prefix = "GH_TOKEN=$(gh auth token --user example-agent) gh issue comment 790 "
        for flag in ("-R ", "--repo="):
            for repo, target in (("org/project", "org/project"), ("org/project", "other/project"),
                                 (None, "org/project")):
                with self.subTest(flag=flag, repo=repo, target=target):
                    result = self.guard(prefix + flag + target + " --body-file b.md", repo=repo)
                    if repo == target:
                        self.assertAllowed(result)
                    else:
                        self.assertEqual(result.returncode, 2, result.stdout)

    def test_uncovered_network_command_is_blocked_with_reason(self):
        result = self.guard("curl https://example.invalid")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertTrue(result.stderr.strip())
        self.assertNotIn("ask", result.stdout)

    def guard(self, command, role="builder", repo=None):
        root = Path(__file__).resolve().parents[1]
        env = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_WORKTREE": str(root.parent),
               "HERDR_TRACKS_ISSUE": "790", "PATH": os.defpath}
        if role:
            env["HERDR_TRACKS_ROLE"] = role
        if repo:
            env["HERDR_TRACKS_REPO"] = repo
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                   "cwd": str(root.parent), "tool_input": {"command": command}}
        return subprocess.run([sys.executable, "-I", str(root / "hooks" / "policy_guard.py")],
                              input=json.dumps(payload), env=env, text=True, capture_output=True)

    def assertAllowed(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.strip(), "")

    def test_policy_distinguishes_view_from_forbidden_edit(self):
        prefix = "GH_TOKEN=$(gh auth token --user example-agent) gh issue "
        edit = prefix + "edit 790 --title changed"
        for role in ("builder", "tester", "reviewer", "test_writer"):
            with self.subTest(role=role):
                self.assertAllowed(self.guard(prefix + "view 790", role))
        for command in (edit, f"sh -c '{edit}'"):
            with self.subTest(command=command):
                result = self.guard(command, "reviewer")
                self.assertEqual(result.returncode, 2, result.stderr)
