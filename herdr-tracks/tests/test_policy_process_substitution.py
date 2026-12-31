import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths


ROOT = Path(__file__).resolve().parents[1]


class ProcessSubstitutionTest(unittest.TestCase):
    def test_only_unquoted_process_substitution_blocks_execution(self):
        ws = Path(_paths.tmpdir()).resolve()
        wt = ws / "worktree/1121/demo"
        wt.mkdir(parents=True)
        box = ws / ".box"
        box.mkdir()
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="builder",
                   HERDR_TRACKS_WS=str(ws), HERDR_TRACKS_WORKTREE=str(wt),
                   HERDR_TRACKS_ISSUE="1121", HERDR_TRACKS_BOX=str(box))
        cases = {
            "cat file": "allow",
            "git commit -m skip": "deny",
            "cat $(unknown_demo_tool x)": "uncovered",
            "cat '<(echo x)'": "allow",
            'cat "<(echo x)"': "allow",
            "cat '>(echo x)'": "allow",
            'cat ">(echo x)"': "allow",
            "cat <(git commit -m skip)": "blocked",
            "cat <(echo x)": "blocked",
            "cat >(echo x)": "blocked",
        }
        for command in ("cat <(unknown_demo_tool x)", "tee >(unknown_demo_tool x)"):
            cases[command] = "blocked"
            for shell in ("sh", "bash"):
                cases[f"{shell} -c '{command}'"] = "blocked"
        for command, expected in cases.items():
            with self.subTest(command=command, seam="cli"):
                result = subprocess.run(
                    [sys.executable, "-I", ROOT / "shared/policy.py", "check-command",
                     command, "--role", "builder", "--worktree", wt, "--cwd", wt],
                    text=True, capture_output=True, env=env, cwd=wt)
                verdict = result.stdout.strip()
                if expected == "blocked":
                    self.assertIn(verdict, ("deny", "uncovered"), result.stderr)
                else:
                    self.assertEqual(verdict, expected, result.stderr)
                self.assertEqual(result.returncode, {"allow": 0, "deny": 2, "uncovered": 3}[verdict])
            with self.subTest(command=command, seam="hook"):
                payload = dict(hook_event_name="PreToolUse", tool_name="Bash",
                               cwd=str(wt), tool_input={"command": command})
                result = subprocess.run(
                    [sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                    input=json.dumps(payload), text=True, capture_output=True, env=env, cwd=wt)
                self.assertEqual(result.returncode, 0 if expected == "allow" else 2, result.stderr)
