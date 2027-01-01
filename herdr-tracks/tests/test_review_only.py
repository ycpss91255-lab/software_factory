import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths
from init_helpers import complete_marker
import test_lead_run


class ReviewOnlyTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir()) / "demo_ws"
        self.repo = self.ws / "src"
        self.repo.mkdir(parents=True)
        complete_marker(str(self.ws))
        self.box = self.ws / ".box"
        self.box.mkdir(exist_ok=True)
        self.config = self.ws / "config.toml"
        self.config.write_text(test_lead_run.BaseResolveTest.CFG % 'code_review="claude"\n')
        self.git("init", "-q", "-b", "topic")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.base = self.commit("before")
        self.head = self.commit("after")
        self.git("branch", "candidate")
        self.driver = self.ws / "driver.py"
        self.driver.write_text("raise SystemExit(1)\n")
        for name in ("gh", "herdr"):
            exe = self.ws / name
            exe.write_text("#!/bin/sh\nexit 1\n")
            exe.chmod(0o755)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def commit(self, value):
        (self.repo / "demo").write_text(value)
        self.git("add", "demo")
        self.git("commit", "-qm", value)
        return self.git("rev-parse", "HEAD")

    def cli(self, start, target, **extra):
        env = dict(os.environ, HOME=str(self.ws), PATH=str(self.ws) + os.pathsep + os.environ["PATH"])
        env.update(extra)
        entry = Path(__file__).resolve().parents[1] / "use" / "lead_run.py"
        return subprocess.run(
            [sys.executable, "-I", entry, "--config", self.config, "--issue", "7", "--slug", "demo",
             "--ws", self.ws, "--cwd", self.repo, "--driver", self.driver,
             "--review-only", target, "--review-from", start],
            cwd=self.ws, env=env, text=True, capture_output=True, timeout=20)

    def test_reject_invalid_review_range_before_dispatch(self):
        for start, target in ((self.base[:8], self.head), (self.base, self.head[:8]),
                              ("a" * 40, self.head), (self.base, "b" * 40),
                              (self.head, self.head), (self.head, self.base)):
            with self.subTest(start=start, target=target):
                result = self.cli(start, target)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(json.loads(result.stdout)["error"])
                self.assertFalse(list(self.box.rglob("*.result.json")))

    def review(self, target, scenario="ok"):
        (self.ws / "herdr").write_text("""#!/bin/sh
case "$*" in
    *"pane close reviewer-spec"*|*"pane close reviewer-standards"*) echo '{}' ;;
    *) exit 1 ;;
esac
""")
        self.driver.write_text("""
import json
import os
from pathlib import Path
import sys

def value(flag):
    return sys.argv[sys.argv.index(flag) + 1]

role = value("--role")
assert role in ("reviewer-spec", "reviewer-standards")
assert value("--name") == "i7-claude-" + role.replace("reviewer-", "review-")
assert value("--kind") == "claude"
assert value("--gh-user") == "rev"
assert value("--audit-role") == "reviewer"
for guard in ("--edit-guard", "--shell-guard"):
    assert "--role reviewer" in value(guard)
assert "--git-email" not in sys.argv
task = Path(value("--task-file")).read_text()
head = os.environ["EXPECTED_HEAD"]
base = os.environ["EXPECTED_BASE"]
assert head in task and base in task
if role == "reviewer-spec" and os.environ["SCENARIO"] == "move":
    import subprocess
    subprocess.run(["git", "-C", os.environ["REPO"], "branch", "-f", "candidate", base], check=True)
result = dict(role=role, head_sha=head, base_sha=base, status="pass", blockers=[])
if role == "reviewer-standards":
    case = os.environ["SCENARIO"]
    if case == "missing":
        result = None
    elif case == "failed":
        result.update(status="fail", blockers=["blocked"])
    elif case == "wrong_head":
        result.update(head_sha=base)
    elif case == "wrong_base":
        result.update(base_sha=head)
    elif case == "duplicate":
        result.update(role="reviewer-spec")
print(json.dumps(dict(status="ok", result=result, pane_id=role)))
""")
        return self.cli(self.base, target, EXPECTED_BASE=self.base, EXPECTED_HEAD=self.head,
                        SCENARIO=scenario, REPO=str(self.repo))

    def summary(self, result, code):
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        output = json.loads(result.stdout)
        path = Path(output["summary_file"])
        self.assertTrue(path.is_file(), output)
        summary = json.loads(path.read_text())
        self.assertEqual(summary["head_sha"], self.head)
        self.assertEqual(summary["base_sha"], self.base)
        self.assertIs(summary["review_only"], True)
        self.assertCountEqual(output["closed_panes"], ["reviewer-spec", "reviewer-standards"])
        return summary

    def test_two_read_only_reviews_without_pr(self):
        summary = self.summary(self.review(self.head), 0)
        self.assertEqual(summary["status"], "pass")
        self.assertIs(summary["branch_moved"], False)
        files = summary["review_files"]
        self.assertEqual(len(set(files)), 2)
        reviews = [json.loads(Path(path).read_text()) for path in files]
        self.assertCountEqual([r["role"] for r in reviews], ["reviewer-spec", "reviewer-standards"])
        for review in reviews:
            self.assertEqual(review["head_sha"], self.head)
            self.assertEqual(review["base_sha"], self.base)
            self.assertEqual(review["status"], "pass")
            self.assertEqual(review["blockers"], [])
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)

    def test_moving_branch_keeps_original_sha(self):
        summary = self.summary(self.review("candidate", "move"), 0)
        self.assertIs(summary["branch_moved"], True)
        self.assertEqual(self.git("rev-parse", "candidate"), self.base)
        self.assertEqual(len(summary["review_files"]), 2)
        for path in summary["review_files"]:
            self.assertEqual(json.loads(Path(path).read_text())["head_sha"], self.head)

    def test_require_two_distinct_passing_results_for_same_range(self):
        for case in ("failed", "missing", "wrong_head", "wrong_base", "duplicate"):
            with self.subTest(case=case):
                summary = self.summary(self.review(self.head, case), 1)
                self.assertNotEqual(summary["status"], "pass")
                self.assertTrue(summary["blockers"])

    def test_review_only_cannot_supply_normal_merge_evidence(self):
        summary = self.summary(self.review(self.head), 0)
        self.assertEqual(summary["status"], "pass")
        normal = self.box / "lead-7.state.json"
        results = [summary, *(json.loads(Path(p).read_text()) for p in summary["review_files"])]
        if normal.exists():
            results.append(json.loads(normal.read_text()))
        evidence = [record for result in results for record in result.get("rounds", {}).values()
                    if record.get("head") == self.head and isinstance(record.get("verdict"), dict)]
        self.assertEqual(evidence, [])
