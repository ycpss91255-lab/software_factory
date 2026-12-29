import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths


class CommitHookTest(unittest.TestCase):
    def test_hook_audits_allowed_and_denied_commands_by_role(self):
        ws = Path(_paths.tmpdir()).resolve()
        wt = ws / "worktree/7/demo"
        wt.mkdir(parents=True)
        box = ws / ".box"
        box.mkdir()
        app = ws / ".herdr-tracks/app/use"
        root = Path(__file__).resolve().parents[1]
        commit = f"python3 -I {app}/commit_tdd.py --worktree {wt} --message-file {box}/i7-commit-msg.txt"
        expected = set()
        for role in ("builder", "test_writer", "reviewer"):
            env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                       HERDR_TRACKS_WS=str(ws), HERDR_TRACKS_WORKTREE=str(wt),
                       HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_BOX=str(box), HERDR_TRACKS_REPO="o/r")
            writer = role != "reviewer"
            cases = {
                "git add tests/test_demo.py": writer,
                commit: writer,
                "git commit -m skip": False,
                "git -c core.hooksPath=empty commit -m skip": False,
                f"touch {ws}/src/.git/hooks/pre-commit": False,
                f"touch {ws}/src/.git/config": False,
                f"touch {ws}/worktree/8/other/tests/test_demo.py": False,
                "GH_TOKEN=$(gh auth token --user example-agent) gh issue view 7 -R o/r": True,
            }
            if role == "builder":
                cases[f"python3 -I {app}/push_branch.py --config {ws}/config.toml --worktree {wt}"] = True
            if role == "reviewer":
                body = box / "i7-codex-review-spec-r2.0123456789abcdef.comment.md"
                cases[f"python3 -I {app}/post_review.py --pr 9 --head {'a' * 40} --body-file {body}"] = True
            for command, allowed in cases.items():
                major = role == "builder" and "worktree/8/other" in command
                expected.add((role, command, "approved" if allowed else "escalate" if major else "rejected"))
                with self.subTest(role=role, command=command):
                    payload = dict(hook_event_name="PreToolUse", tool_name="Bash",
                                   cwd=str(wt), tool_input={"command": command})
                    result = subprocess.run([sys.executable, "-I", str(root / "hooks/policy_guard.py")],
                                            input=json.dumps(payload), text=True, capture_output=True,
                                            cwd=wt, env=env)
                    self.assertEqual(result.returncode, 0 if allowed else 2, result.stderr)
                    if allowed:
                        self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")
                    else:
                        self.assertTrue(result.stderr.strip())
        audit = box / "approvals-7.jsonl"
        self.assertTrue(audit.is_file(), "missing approvals-7.jsonl")
        entries = [json.loads(line) for line in audit.read_text().splitlines()]
        self.assertCountEqual([(role, action) for role, _, action in expected],
                              [(e["role"], e["action"]) for e in entries])
        for role, command, action in expected:
            if command.startswith("git "):
                self.assertIn((role, command, action), {(e["role"], e["target"], e["action"]) for e in entries})
