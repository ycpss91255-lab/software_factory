import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
import policy

FILE = "tests/test_path.py"
OLD = """import unittest
from unittest.mock import Mock
from pathlib import Path

class Paths(unittest.TestCase):
    def test_path(self):
        value = Mock(return_value='a')()
        self.assertTrue(value)
        self.assertEqual(value, 'a')

    def test_other(self):
        pass
"""
NEW = OLD.replace("Mock(return_value='a')()", "Path('a').name")


class DecisionChecks(unittest.TestCase):
    def check(self, category, before, after, evidence, allowed):
        script = Path(_paths._ROOT) / "use" / "lead_decision.py"
        self.assertTrue(script.is_file(), "missing lead decision CLI")
        root = Path(_paths.tmpdir())
        for folder, files in (("before", before), ("after", after)):
            for name, data in files.items():
                path = root / folder / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data if isinstance(data, bytes) else data.encode())
        result = subprocess.run([sys.executable, "-I", str(script), "--category", category,
                                 "--before", str(root / "before"), "--after", str(root / "after")],
                                input=json.dumps(evidence), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0 if allowed else 1, result)
        report = json.loads(result.stdout)
        self.assertEqual(report["category"], category)
        self.assertIs(report["allowed"], allowed)
        self.assertTrue(report["checks"])
        if allowed:
            rule = policy.load()["lead_whitelist"][category]
            self.assertEqual(script.name, rule["script"])
            self.assertEqual(set(report["checks"]), set(rule["checks"]))
        for check in report["checks"].values():
            self.assertTrue(check["command"])
            self.assertTrue(check["result"])
        self.assertEqual(all(c["passed"] is True for c in report["checks"].values()), allowed)

    def test_strengthening_requires_all_checks(self):
        evidence = dict(scope=[FILE], reversible=True, external_writes=[],
                        red_names=["test_path"], replay={"red": ["test_path"], "green": True})

        def verify(allowed, source=NEW, extra=None, **changes):
            self.check("strengthen_tests", {FILE: OLD}, {FILE: source, **(extra or {})},
                       evidence | changes, allowed)

        verify(True)
        verify(False, NEW.replace("        self.assertTrue(value)\n", ""))
        verify(False, NEW.replace("    def test_path", "    @unittest.skip('x')\n    def test_path"))
        verify(False, NEW.split("    def test_other")[0])
        verify(False, NEW.replace("test_path", "test_renamed"))
        for path in ("src/path.py", ".github/tests/test_gate.py"):
            verify(False, extra={path: NEW}, scope=[FILE, path])
        verify(False, scope=["tests/test_other.py"])
        verify(False, reversible=False)
        verify(False, external_writes=["delete_branch"])
        verify(False, replay={"red": [], "green": True})
        verify(False, replay={"red": ["test_path"], "green": False})
        verify(False, replay=None)

    def test_stash_requires_byte_exact_local_restore_without_push(self):
        path = "src/path.py"
        original = b"x = 1\r\n"
        evidence = dict(scope=[path], reversible=True, external_writes=[], issue=7, worktree_issue=7,
                        pushed_uncommitted=False)

        def verify(allowed, restored=original, **changes):
            self.check("stash_builder", {path: original}, {path: restored}, evidence | changes, allowed)

        verify(True)
        verify(False, b"x = 1\n")
        verify(False, worktree_issue=8)
        verify(False, pushed_uncommitted=True)
        verify(False, external_writes=["delete_branch"])
        verify(False, scope=[])
