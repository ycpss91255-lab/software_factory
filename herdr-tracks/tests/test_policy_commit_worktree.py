import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths


class CommitWorktreeTest(unittest.TestCase):
    def test_commit_commands_only_reach_the_agents_own_worktree(self):
        ws = Path(_paths.tmpdir()).resolve()
        own, other = ws / "worktree/7/demo", ws / "worktree/8/other"
        box = ws / ".box"
        for path in (own, other, box):
            path.mkdir(parents=True)
        guard = Path(__file__).resolve().parents[1] / "hooks/policy_guard.py"
        script = f"python3 -I {ws}/.herdr-tracks/app/use/commit_tdd.py --message-file {box}/i7-commit-msg.txt"
        cases = {
            f"{script} --worktree {own}": 0,
            f"{script} --worktree {other}": 2,
            "git add tests/test_demo.py": 0,
            f"GIT_DIR={ws}/src/.git/worktrees/other git add tests/test_demo.py": 2,
            f"GIT_INDEX_FILE={ws}/src/.git/worktrees/other/index git add tests/test_demo.py": 2,
        }
        for role in ("builder", "test_writer"):
            env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                       HERDR_TRACKS_WS=str(ws), HERDR_TRACKS_WORKTREE=str(own),
                       HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_BOX=str(box), HERDR_TRACKS_REPO="o/r")
            for command, code in cases.items():
                with self.subTest(role=role, command=command.replace(str(ws), "<ws>")):
                    payload = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(own),
                                   tool_input={"command": command})
                    result = subprocess.run([sys.executable, "-I", str(guard)], input=json.dumps(payload),
                                            text=True, capture_output=True, cwd=own, env=env)
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    if code:
                        self.assertTrue(result.stderr.strip())
