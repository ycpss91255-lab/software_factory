import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths


SCRIPT = Path(__file__).resolve().parents[1] / "use" / "full_suite.py"
GH = """#!/usr/bin/env python3
import json
from pathlib import Path
import re
import sys

args = sys.argv[1:]
head, base = Path(__file__).with_name("refs").read_text().split()
match = re.search(r"repos/o/r/(?:statuses|commits)/([0-9a-f]{40})", " ".join(args))
sha = match[1] if match else head
log = Path(__file__).with_name(sha + ".json")
rows = json.loads(log.read_text()) if log.exists() else []
if args[:3] == ["pr", "view", "12"]:
    print(json.dumps(dict(url="https://github.com/o/r/pull/12", state="OPEN",
                          headRefOid=head, baseRefOid=base, baseRefName="agent")))
elif args[:2] == ["api", "user"]:
    print("fin")
elif args[:2] == ["api", "repos/o/r/branches/agent"]:
    branch = log.with_name("agent")
    if branch.with_suffix(".unavailable").exists():
        sys.exit(1)
    tip = branch.read_text() if branch.exists() else base
    print(tip if "--jq" in args else json.dumps({"commit": {"sha": tip}}))
elif "repos/o/r/statuses/" + sha in args and "POST" in args:
    fields = dict(arg.split("=", 1) for arg in args if "=" in arg)
    rows.insert(0, dict(fields, creator={"login": "fin"}, sha=sha))
    log.write_text(json.dumps(rows))
elif any(arg.split("?")[0] == "repos/o/r/commits/" + sha + "/statuses" for arg in args):
    if log.with_suffix(".unavailable").exists():
        sys.exit(1)
    change = log.with_suffix(".refs")
    if change.exists():
        log.with_name("refs").write_text(change.read_text())
    print(json.dumps([rows]))
else:
    sys.exit(str(args))
"""


class PretestQueueTest(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def commit(self, message):
        self.git("add", "data")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        self.root = Path(_paths.tmpdir()).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "agent")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.data = self.repo / "data"
        self.data.write_text("base")
        self.base = self.commit("base")
        self.git("checkout", "-qb", "feature")
        self.data.write_text("feature")
        self.source = self.commit("prediction")
        self.calls = self.root / "calls"
        tool = self.root / "gh"
        tool.write_text(GH)
        tool.chmod(0o755)
        (self.root / "suite.py").write_text(
            "from pathlib import Path\n"
            "root = Path(__file__).parent\n"
            "with (root / 'calls').open('a') as log: log.write('x')\n"
            "print('tests=1')\n"
            "raise SystemExit(int((root / 'exit').read_text()))\n")
        self.config = self.root / "config.toml"
        self.config.write_text('[forge]\nfull_suite_command = "python3 -I ../suite.py"\n')

    def suite(self, code=0):
        head = self.git("rev-parse", "HEAD")
        (self.root / "exit").write_text(str(code))
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                   GH_TOKEN="fixture")
        (self.root / "refs").write_text(head + " " + self.base)
        result = subprocess.run([sys.executable, "-I", str(SCRIPT), "--pr", "12", "--head", head,
                                 "--worktree", str(self.repo), "--config", str(self.config)],
                                env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        rows = json.loads((self.root / (head + ".json")).read_text())
        self.assertEqual(rows[0]["state"], "failure" if code else "success")
        return json.dumps(rows[0])

    def test_matching_trees_reuse_success_and_report_source(self):
        self.suite()
        self.assertNotEqual(self.commit("actual"), self.source)
        report = self.suite()
        self.assertEqual(self.calls.read_text(), "x")
        self.assertIn(self.source, report)

    def test_unavailable_source_status_requires_fresh_run(self):
        self.suite()
        (self.root / (self.source + ".unavailable")).touch()
        self.assertNotEqual(self.commit("actual"), self.source)
        self.suite()
        self.assertEqual(self.calls.read_text(), "xx")

    def test_unavailable_base_branch_requires_fresh_run(self):
        self.suite()
        (self.root / "agent.unavailable").touch()
        head = self.commit("actual")
        self.assertNotEqual(head, self.source)
        (self.root / "refs").write_text(head + " " + self.base)
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                   GH_TOKEN="fixture")
        result = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--pr", "12", "--head", head,
             "--worktree", str(self.repo), "--config", str(self.config)],
            env=env, text=True, capture_output=True)
        self.assertEqual(self.calls.read_text(), "xx", result.stdout + result.stderr)

    def test_other_publisher_requires_fresh_run(self):
        self.suite()
        status = self.root / (self.source + ".json")
        rows = json.loads(status.read_text())
        self.assertEqual(rows[0]["state"], "success")
        rows[0]["creator"]["login"] = "other"
        status.write_text(json.dumps(rows))
        self.commit("actual")
        self.suite()
        self.assertEqual(self.calls.read_text(), "xx")

    def test_refs_changed_during_reuse_prevent_success(self):
        self.suite()
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                   GH_TOKEN="fixture")
        for ref in ("head", "base"):
            with self.subTest(ref=ref):
                head = self.commit("actual " + ref)
                refs = self.root / "refs"
                refs.write_text(head + " " + self.base)
                changed = self.source + " " + self.base if ref == "head" else head + " " + self.source
                (self.root / (self.source + ".refs")).write_text(changed)
                result = subprocess.run(
                    [sys.executable, "-I", str(SCRIPT), "--pr", "12", "--head", head,
                     "--worktree", str(self.repo), "--config", str(self.config)],
                    env=env, text=True, capture_output=True)
                self.assertEqual(refs.read_text(), changed)
                self.assertEqual(self.calls.read_text(), "x")
                rows = json.loads((self.root / (head + ".json")).read_text())
                self.assertNotIn("success", [row["state"] for row in rows])
                self.assertNotEqual(result.returncode, 0)

    def advance_base(self, value):
        self.git("checkout", "-q", "agent")
        self.data.write_text(value)
        self.base = self.commit(value)
        self.git("checkout", "-q", "feature")

    def test_stale_pr_base_requires_fresh_run_after_branch_advances(self):
        self.suite()
        stale = self.base
        self.advance_base("previous PR")
        (self.root / "agent").write_text(self.base)
        self.base = stale
        self.commit("actual")
        self.suite()
        self.assertEqual(self.calls.read_text(), "xx")

    def test_changed_tree_or_base_requires_new_run(self):
        self.suite()
        self.data.write_text("changed")
        self.commit("new head")
        self.suite()
        self.assertEqual(self.calls.read_text(), "xx")
        self.advance_base("new base")
        self.suite()
        self.assertEqual(self.calls.read_text(), "xxx")

    def test_separately_built_merge_is_matched_by_content(self):
        predicted_base = self.base
        self.suite()
        self.advance_base("base")
        self.assertNotEqual(self.base, predicted_base)
        self.git("reset", "-q", "--soft", "HEAD^")
        self.assertNotEqual(self.commit("actual merge"), self.source)
        report = self.suite()
        self.assertEqual(self.calls.read_text(), "x")
        self.assertIn(self.source, report)
        self.advance_base("other base")
        self.commit("merge on other base")
        self.suite()
        self.assertEqual(self.calls.read_text(), "xx")

    def test_branch_advancing_during_run_prevents_success(self):
        stale = self.base
        self.advance_base("previous PR")
        branch = self.root / "agent"
        branch.write_text(stale)
        (self.root / "refs").write_text(self.source + " " + stale)
        (self.root / "exit").write_text("0")
        script = self.root / "suite.py"
        script.write_text(script.read_text().replace(
            "print('tests=1')",
            f"(root / 'agent').write_text('{self.base}')\nprint('tests=1')"))
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                   GH_TOKEN="fixture")
        result = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--pr", "12", "--head", self.source,
             "--worktree", str(self.repo), "--config", str(self.config)],
            env=env, text=True, capture_output=True)
        self.assertEqual(branch.read_text(), self.base)
        rows = json.loads((self.root / (self.source + ".json")).read_text())
        self.assertNotIn("success", [row["state"] for row in rows])
        self.assertNotEqual(result.returncode, 0)

    def test_previous_pr_changes_during_prediction(self):
        self.advance_base("previous PR v1")
        first = self.base
        self.advance_base("previous PR v2")
        replacement = self.base
        self.base = first
        script = self.root / "suite.py"
        script.write_text(script.read_text().replace(
            "print('tests=1')",
            f"(root / 'refs').write_text('{self.source} {replacement}')\nprint('tests=1')"))
        (self.root / "refs").write_text(self.source + " " + first)
        (self.root / "exit").write_text("0")
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                   GH_TOKEN="fixture")
        subprocess.run([sys.executable, "-I", str(SCRIPT), "--pr", "12", "--head", self.source,
                        "--worktree", str(self.repo), "--config", str(self.config)],
                       env=env, text=True, capture_output=True)
        self.assertEqual((self.root / "refs").read_text(), self.source + " " + replacement)
        self.base = replacement
        self.suite()
        self.assertEqual(self.calls.read_text(), "xx")

    def test_unsuccessful_run_is_not_reused_by_matching_commit(self):
        self.suite(code=1)
        self.commit("same content after failure")
        self.suite()
        self.assertEqual(self.calls.read_text(), "xx")
        self.data.write_text("other")
        interrupted = self.commit("interrupted")
        script = self.root / "suite.py"
        complete = script.read_text()
        script.write_text(complete.replace(
            "print('tests=1')", "import os\nos.kill(os.getppid(), 9)\nprint('tests=1')"))
        (self.root / "refs").write_text(interrupted + " " + self.base)
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                   GH_TOKEN="fixture")
        result = subprocess.run([sys.executable, "-I", str(SCRIPT), "--pr", "12",
                                 "--head", interrupted, "--worktree", str(self.repo),
                                 "--config", str(self.config)],
                                env=env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls.read_text(), "xxx")
        script.write_text(complete)
        tested = self.commit("same content after interruption")
        self.suite()
        self.assertEqual(self.calls.read_text(), "xxxx")
        self.commit("same content after success")
        report = self.suite()
        self.assertEqual(self.calls.read_text(), "xxxx")
        self.assertIn(tested, report)

    def test_only_successful_retry_can_supply_prediction(self):
        self.suite(code=1)
        status = self.root / (self.source + ".json")
        pending = json.loads(status.read_text())[1]
        self.assertEqual(pending["state"], "pending")
        self.suite()
        self.assertEqual(self.calls.read_text(), "xx")
        self.data.write_text("other")
        interrupted = self.commit("interrupted")
        (self.root / (interrupted + ".json")).write_text(
            json.dumps([dict(pending, sha=interrupted)]))
        self.suite()
        self.assertEqual(self.calls.read_text(), "xxx")
        self.commit("actual after retry")
        report = self.suite()
        self.assertEqual(self.calls.read_text(), "xxx")
        self.assertIn(interrupted, report)
