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
OPEN_PR_BODY = """Closes #673

## 事件
固定入口逾時。

## Commit 對照表
| 行為 | 紅 | 綠 | 整理 |
|---|---|---|---|
| 逾時 | abc1234 | def5678 | |

## Test seams
- 固定入口腳本的結束碼與輸出｜抓得到：git 或 gh 不結束｜抓不到：網路慢但未逾時

## 未涵蓋
無。

## 檢查結果
全部測試通過。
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

    def test_open_pr_timeout_reports_failed_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("git", "gh"):
                tool = root / name
                tool.write_text(f"#!{sys.executable}\n" + FAKE.replace('["pr", "view"]', '["pr", "list"]'),
                                encoding="utf-8")
                tool.chmod(0o700)
            config = root / "config.toml"
            config.write_text(CONFIG + '[workspace]\ndefault_branch = "agent"\n', encoding="utf-8")
            title = root / "title.txt"
            title.write_text("逾時測試（#673）", encoding="utf-8")
            body = root / "body.md"
            body.write_text(OPEN_PR_BODY, encoding="utf-8")
            env = dict(os.environ, PATH=tmp, GH_TOKEN="fake-credential",
                       HERDR_TRACKS_SUBPROCESS_TIMEOUT="1")
            args = ["--config", config, "--worktree", root, "--title-file", title, "--body-file", body]
            try:
                result = subprocess.run([sys.executable, "-I", USE / "open_pr.py", *args],
                                        cwd=root, env=env, capture_output=True, text=True, timeout=5)
            except subprocess.TimeoutExpired:
                self.fail("open_pr.py 等待 gh pr list 超過 5 秒仍未返回")
            self.assertEqual(result.returncode, 1, result)
            self.assertEqual(json.loads(result.stdout.splitlines()[0])["status"], "failed")
            output = result.stdout + result.stderr
            self.assertRegex(output, r"(?i)逾時|超時|time(?:d)?\s*out")
            self.assertIn("gh", output)
            self.assertIn("pr list", output)
