import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_go_policy import POLICY, ROLES
from test_go_script_policy import SCRIPT, configured
from test_go_wrapper_policy import CONFIG, PREFIX


class GoWorktreePolicy(unittest.TestCase):
    def test_reject_outside_worktree(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory)
            wt = ws / "worktree/1/x"
            sub = wt / "sub"
            sub.mkdir(parents=True)
            outside = wt.with_name("x-other")
            outside.mkdir()
            (sub / "pkg").symlink_to(outside, target_is_directory=True)
            config = ws / "config.toml"
            for runner, settings in (("go test", ""), (PREFIX.strip(), CONFIG),
                                     (f"bash {SCRIPT}", configured(SCRIPT))):
                config.write_text(settings)
                for role in ROLES:
                    for cwd, command in (
                        (outside, f"{runner} ./..."),
                        (wt, f"cd sub && {runner} ./pkg/..."),
                    ):
                        with self.subTest(role=role, command=command):
                            result = subprocess.run(
                                [sys.executable, "-I", POLICY, "check-command", "--role", role,
                                 "--cwd", cwd, "--worktree", wt, "--box", ws / ".box",
                                 "--ws", ws, "--config-dir", ws, command],
                                env=dict(os.environ, HERDR_TRACKS_CONFIG=str(config)),
                                capture_output=True, text=True)
                            self.assertIn(result.stdout.strip(), ("deny", "uncovered"), result.stderr)
