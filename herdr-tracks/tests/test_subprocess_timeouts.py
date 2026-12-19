import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _paths  # noqa: F401


USE = Path(__file__).resolve().parents[1] / "use"
CONFIG = """
[forge]
host = "github.com"
repo = "o/r"
[forge.accounts]
admin = "owner-a"
lead = "lead-a"
builder = "builder-a"
"""
FAKE = """
import os
import subprocess
import sys
import time

args = sys.argv[1:]
if args == ["hold"]:
    for _ in range(300):
        if not os.path.exists(__file__):
            break
        time.sleep(0.05)
elif "symbolic-ref" in args:
    print("fix/673-timeouts" if args[-1] == "HEAD" else "origin/agent")
elif "get-url" in args:
    print("https://github.com/o/r.git")
elif args[:2] == ["auth", "token"]:
    print("fake-credential")
elif "push" in args:
    os.execv(sys.executable, [sys.executable, __file__, "hold"])
elif args[:2] == ["pr", "view"]:
    subprocess.Popen([sys.executable, __file__, "hold"])
else:
    sys.exit(3)
"""


class FixedEntryTimeout(unittest.TestCase):
    def test_timeout_reports_failed_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("git", "gh"):
                tool = root / name
                tool.write_text(f"#!{sys.executable}\n" + FAKE, encoding="utf-8")
                tool.chmod(0o700)
            config = root / "config.toml"
            config.write_text(CONFIG, encoding="utf-8")
            body = root / "body.md"
            body.write_text("review", encoding="utf-8")
            env = dict(os.environ, PATH=tmp, GH_TOKEN="fake-credential",
                       HERDR_TRACKS_SUBPROCESS_TIMEOUT="1")
            cases = [
                ("push_branch.py", ["--config", config, "--worktree", root], "git", "push"),
                ("post_review.py", ["--pr", "1", "--head", "a" * 40, "--body-file", body], "gh", "pr view"),
            ]
            for script, args, tool, command in cases:
                with self.subTest(script=script):
                    try:
                        result = subprocess.run([sys.executable, "-I", USE / script, *args],
                                                cwd=root, env=env, capture_output=True, text=True, timeout=5)
                    except subprocess.TimeoutExpired:
                        self.fail(f"{script} 等待 {tool} {command} 超過 5 秒仍未返回")
                    self.assertEqual(result.returncode, 1, result)
                    self.assertEqual(json.loads(result.stdout.splitlines()[0])["status"], "failed")
                    output = result.stdout + result.stderr
                    self.assertRegex(output, r"(?i)逾時|超時|time(?:d)?\s*out")
                    self.assertIn(tool, output)
                    self.assertIn(command, output)
