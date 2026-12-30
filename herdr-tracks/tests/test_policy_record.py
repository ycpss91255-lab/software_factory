import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_gates import R, pr

OLD = "2020-01-01T00:00:00Z"
SINCE = "2020-01-02T00:00:00Z"
NEW = "2020-01-03T00:00:00Z"


def check(snapshot, expected, trusted=("lead", "owner")):
    script = Path(__file__).resolve().parents[1] / "gates" / "pr_gates.py"
    with tempfile.TemporaryDirectory() as tmp:
        setting = Path(tmp, ".herdr-tracks/settings/commit_lint_since.json")
        setting.parent.mkdir(parents=True)
        setting.write_text(json.dumps({"version": 2, "shas": [R], "since": SINCE}), encoding="utf-8")
        config = Path(tmp, "gates.toml")
        config.write_text(f"trusted_authors = {json.dumps(list(trusted))}\n", encoding="utf-8")
        result = subprocess.run([sys.executable, "-I", str(script), "/dev/stdin", "--config", str(config)],
                                input=json.dumps(snapshot), text=True, capture_output=True, cwd=tmp)
    if result.returncode != expected:
        raise AssertionError(f"expected {expected}, got {result.returncode}\n{result.stdout}{result.stderr}")


def decision(key, summary):
    return {"author": "owner", "body": (
        f"結論：{summary}\n\nowner 決定（2026-12-31）\n\n決定：{summary}\n"
        f"理由：符合驗收條件\n依據：https://example.org/issues/7\n\n[decision:{key}]")}


class PolicyRecordTest(unittest.TestCase):
    def test_policy_requires_decision_comment(self):
        snapshot = dict(pr(), createdAt=NEW)
        check(snapshot, 0)
        change = dict(path="herdr-tracks/policy.default.toml", additions=1, deletions=1)
        snapshot["files"].append(change)
        snapshot["commits"][-1]["files"].append(change)
        check(dict(snapshot, createdAt=OLD), 0)
        check(dict(snapshot, comments=[decision("d1", "同意修改政策檔 policy.default.toml")]), 0)
        for comments in ([], [{"author": "owner", "body": "已同意修改政策檔"}]):
            with self.subTest(comments=comments):
                check(dict(snapshot, comments=comments), 1)
