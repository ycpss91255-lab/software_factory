import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths


ROOT = Path(__file__).resolve().parents[1]


class ProcessSubstitutionFormsTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir()).resolve()
        self.wt = self.ws / "worktree/1121/demo"
        self.wt.mkdir(parents=True)
        self.box = self.ws / ".box"
        self.box.mkdir()
        self.env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="builder",
                        HERDR_TRACKS_WS=str(self.ws), HERDR_TRACKS_WORKTREE=str(self.wt),
                        HERDR_TRACKS_ISSUE="1121", HERDR_TRACKS_BOX=str(self.box))

    def cli(self, command):
        result = subprocess.run(
            [sys.executable, "-I", ROOT / "shared/policy.py", "check-command", command,
             "--role", "builder", "--ws", self.ws, "--box", self.box,
             "--worktree", self.wt, "--cwd", self.wt],
            text=True, capture_output=True, env=self.env, cwd=self.wt)
        return result.stdout.strip(), result.returncode

    def hook(self, command):
        payload = dict(hook_event_name="PreToolUse", tool_name="Bash",
                       cwd=str(self.wt), tool_input={"command": command})
        return subprocess.run(
            [sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
            input=json.dumps(payload), text=True, capture_output=True,
            env=self.env, cwd=self.wt).returncode

    def test_quotes_elsewhere_do_not_change_unquoted_substitution(self):
        for command in ("cat 'a' <(echo x)", 'cat "it\'s" <(echo x)', "cat '\"' <(echo x)",
                        "cat '<(a)' <(echo x)", 'cat "<(a)" >(echo x)', "cat a; cat <(echo x)"):
            with self.subTest(command=command, seam="cli"):
                self.assertEqual(self.cli(command), ("uncovered", 3))
            with self.subTest(command=command, seam="hook"):
                self.assertEqual(self.hook(command), 2)
        for command in ("sh -c 'cat \"<(echo x)\"'", "bash -c \"cat '>(echo x)'\"",
                        "cat <<'EOF'\n<(echo x)\nEOF", "cat <a", "cat < a", "cat a 2>&1",
                        f"cat a > {self.box}/log"):
            with self.subTest(command=command, seam="cli"):
                self.assertEqual(self.cli(command), ("allow", 0))
            with self.subTest(command=command, seam="hook"):
                self.assertEqual(self.hook(command), 0)

    def test_forbidden_command_stays_blocked_inside_wrapped_substitution(self):
        for forbidden, direct in (("git commit -m skip", ("deny", 2)),
                                  ("pip install demo", ("uncovered", 3))):
            with self.subTest(command=forbidden, seam="cli"):
                self.assertEqual(self.cli(forbidden), direct)
            for inner in (f"cat <({forbidden})", f"tee >({forbidden})"):
                for command in (inner, f"sh -c '{inner}'", f"bash -c '{inner}'"):
                    with self.subTest(command=command, seam="cli"):
                        self.assertIn(self.cli(command), (("deny", 2), ("uncovered", 3)))
                    with self.subTest(command=command, seam="hook"):
                        self.assertEqual(self.hook(command), 2)


if __name__ == "__main__":
    unittest.main()
