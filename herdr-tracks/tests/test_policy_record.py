import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_gates import F, R, R2, REFACTOR_MSG, commit, pr

OLD = "2020-01-01T00:00:00Z"
SINCE = "2020-01-02T00:00:00Z"
NEW = "2020-01-03T00:00:00Z"


def check(snapshot, expected, trusted=("lead", "owner"), *, decision_since=None, extra_config=""):
    script = Path(__file__).resolve().parents[1] / "gates" / "pr_gates.py"
    with tempfile.TemporaryDirectory() as tmp:
        setting = Path(tmp, ".herdr-tracks/settings/commit_lint_since.json")
        setting.parent.mkdir(parents=True)
        setting.write_text(json.dumps({"version": 2, "shas": [R], "since": SINCE}), encoding="utf-8")
        if decision_since:
            setting.with_name("decision_records_since.json").write_text(
                json.dumps({"since": decision_since}), encoding="utf-8")
        config = Path(tmp, "gates.toml")
        config.write_text(f"trusted_authors = {json.dumps(list(trusted))}\n{extra_config}", encoding="utf-8")
        result = subprocess.run([sys.executable, "-I", str(script), "/dev/stdin", "--config", str(config)],
                                input=json.dumps(snapshot), text=True, capture_output=True, cwd=tmp)
    if result.returncode != expected:
        raise AssertionError(f"expected {expected}, got {result.returncode}\n{result.stdout}{result.stderr}")
    return result.stdout


def decision(key, summary):
    return {"author": "owner", "body": (
        f"結論：{summary}\n\nowner 決定（2026-12-31）\n\n決定：{summary}\n"
        f"理由：符合驗收條件\n依據：https://example.org/issues/7\n\n[decision:{key}]")}


def add_policy_change(snapshot, change):
    snapshot["files"].append(change)
    snapshot["commits"][-1]["files"].append(change)
    path = change["path"]
    old = change.get("previous_filename", path)
    diff = f"diff --git a/{old} b/{path}\n"
    if old != path:
        diff += f"similarity index 100%\nrename from {old}\nrename to {path}\n"
    else:
        diff += f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-# old\n+# new\n"
    snapshot.update(diff=diff, sources={path: "# new\n"})


class PolicyRecordTest(unittest.TestCase):
    def test_policy_renamed_in_two_commits_requires_record(self):
        snapshot = dict(pr(), createdAt=NEW)
        first = dict(path="herdr-tracks/rules.toml", previous_filename="herdr-tracks/policy.default.toml",
                     additions=0, deletions=0)
        second = dict(path="herdr-tracks/config.toml", previous_filename=first["path"], additions=0, deletions=0)
        snapshot["files"].append(dict(path=second["path"], additions=0, deletions=0))
        snapshot["commits"][-1]["files"].append(first)
        snapshot["commits"].append(commit("refactor(x): （REFACTOR）整理（#7）", [second], F, REFACTOR_MSG))
        snapshot["body"] = snapshot["body"].replace("\n\n## Test seams", f"\n| 整理 | {F} | |\n\n## Test seams")
        check(dict(snapshot, comments=[decision("d1", "同意修改政策檔 policy.default.toml")]), 0)
        check(snapshot, 1)

    def test_policy_renamed_through_long_chain_requires_record(self):
        snapshot = dict(pr(), createdAt=NEW)
        names = [f"herdr-tracks/{name}" for name in ("policy.default.toml", "a.toml", "b.toml", "c.toml")]
        moves = [dict(path=new, previous_filename=old, additions=0, deletions=0) for old, new in zip(names, names[1:])]
        snapshot["files"].append(dict(path=names[-1], additions=0, deletions=0))
        snapshot["commits"][-1]["files"].append(moves[0])
        for sha, move in zip((F, R2), moves[1:]):
            snapshot["commits"].append(commit("refactor(x): （REFACTOR）整理（#7）", [move], sha, REFACTOR_MSG))
            snapshot["body"] = snapshot["body"].replace("\n\n## Test seams", f"\n| 整理 | {sha} | |\n\n## Test seams")
        check(dict(snapshot, comments=[decision("d1", "同意修改政策檔 policy.default.toml")]), 0)
        check(snapshot, 1)

    def test_open_policy_pr_predates_decision_gate_only(self):
        snapshot = dict(pr(), state="OPEN")
        change = dict(path="herdr-tracks/policy.default.toml", additions=1, deletions=1)
        add_policy_change(snapshot, change)
        upgrade = "2020-01-04T00:00:00Z"
        check(dict(snapshot, createdAt="2020-01-05T00:00:00Z"), 1, decision_since=upgrade)
        check(dict(snapshot, createdAt=NEW), 0, decision_since=upgrade)

    def test_policy_requires_decision_comment(self):
        snapshot = dict(pr(), createdAt=NEW)
        check(snapshot, 0)
        change = dict(path="herdr-tracks/policy.default.toml", additions=1, deletions=1)
        add_policy_change(snapshot, change)
        check(dict(snapshot, createdAt=OLD), 0)
        check(dict(snapshot, comments=[decision("d1", "同意修改政策檔 policy.default.toml")]), 0)
        for comments in ([], [{"author": "owner", "body": "已同意修改政策檔"}]):
            with self.subTest(comments=comments):
                check(dict(snapshot, comments=comments), 1)

    def test_policy_record_cannot_be_bypassed(self):
        policy = "herdr-tracks/policy.default.toml"
        edited = dict(path=policy, additions=1, deletions=1)
        renamed = dict(path="herdr-tracks/rules.toml", previous_filename=policy, additions=0, deletions=0)
        approved = decision("d1", "同意修改政策檔 policy.default.toml")
        for name, change, comment, created in (
            ("unrelated", edited, decision("d2", "批准安裝相依"), NEW),
            ("untrusted", edited, dict(approved, author="guest"), NEW),
            ("marker only", edited, {"author": "owner", "body": "修改 policy.default.toml [decision:d1]"}, NEW),
            ("renamed", renamed, None, NEW),
            ("no created time", edited, None, None),
        ):
            with self.subTest(name=name):
                snapshot = dict(pr(), createdAt=created)
                if created is None:
                    del snapshot["createdAt"]
                add_policy_change(snapshot, change)
                check(dict(snapshot, comments=[approved]), 0)
                check(dict(snapshot, comments=[comment] if comment else []), 1)
