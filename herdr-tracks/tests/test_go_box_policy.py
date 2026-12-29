import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_go_policy import POLICY, ROLES
from test_go_script_policy import SCRIPT, configured
from test_go_wrapper_policy import CONFIG, PREFIX


class GoBoxPolicy(unittest.TestCase):
    def test_reject_box_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory).resolve()
            wt = ws / "worktree/1/x"
            wt.mkdir(parents=True)
            box = ws / ".box"
            box.mkdir()
            config = ws / "config.toml"
            for runner, settings in (("go test", ""), (PREFIX.strip(), CONFIG),
                                     (f"bash {SCRIPT}", configured(SCRIPT))):
                config.write_text(settings)
                for role in ROLES:
                    for cwd, prefix in ((box, ""), (wt, f"cd {box} && "), (wt, f"cd {box}; "),
                                        (wt, f"cd '{box}' && "), (wt, "cd ../../../.box && ")):
                        with self.subTest(role=role, runner=runner, prefix=prefix):
                            result = subprocess.run(
                                [sys.executable, "-I", POLICY, "check-command", "--role", role,
                                 "--cwd", cwd, "--worktree", wt, "--box", box,
                                 "--ws", ws, "--config-dir", ws, f"{prefix}{runner} ./..."],
                                env=dict(os.environ, HERDR_TRACKS_CONFIG=str(config)),
                                capture_output=True, text=True)
                            self.assertIn(result.stdout.strip(), ("deny", "uncovered"), result.stderr)
