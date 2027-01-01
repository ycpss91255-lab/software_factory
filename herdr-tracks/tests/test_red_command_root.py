import json
import subprocess
import sys
import unittest
from pathlib import Path

import test_commit_tdd as tdd
from test_commit_roles import RoleBase, TW, TW_EMAIL


ROOT = "python3 -I -m unittest discover -s pkg/tests -p test_x.py -k test_x"
LOCAL = ROOT.replace("pkg/tests", "tests")
PREFIXED = "cd pkg && " + LOCAL
LINT = Path(__file__).resolve().parents[1] / "gates" / "commit_lint.py"


def message(*commands):
    return tdd.RED.replace(tdd.RED.splitlines()[3].strip(), "\n  ".join(commands))


class RedCommandRoot(unittest.TestCase):
    git = tdd.RealGitTest.git
    commit = tdd.RealGitTest.commit

    def setUp(self):
        tdd.RealGitTest.setUp(self)
        self.cfg = Path(self.ws, "cfg.toml")
        self.cfg.write_text(f'[forge.accounts]\ntest_writer = "{TW}"\n', encoding="utf-8")
        RoleBase.role_record(self, "test_writer", TW, TW_EMAIL, str(self.cfg))
        for key in tdd.IDENT.keys() - {"PATH"}:
            self.env[key] = TW_EMAIL if key.endswith("EMAIL") else TW
        self.stage("other/tests")
        self.git(self.wt, "commit", "-qm", "baseline")
        self.git(self.wt, "update-ref", "refs/remotes/origin/agent", "HEAD")
        self.stage("pkg/tests")

    def stage(self, directory):
        case = Path(self.wt, directory, "test_x.py")
        case.parent.mkdir(parents=True)
        case.write_text("import unittest\nclass X(unittest.TestCase):\n    def test_x(self): self.fail()\n")
        self.git(self.wt, "add", directory)

    def test_missing_start_directory_suggests_correct_command(self):
        rc, out = self.commit(message(LOCAL), "red.txt")
        self.assertNotEqual(rc, 0, out)
        self.assertRegex(out, r"-s pkg/tests|cd pkg && .*?-s tests")

    def test_unchanged_namesake_in_second_command_is_rejected(self):
        rc, out = self.commit(message(ROOT, "cd other && " + LOCAL), "red.txt")
        self.assertNotEqual(rc, 0, out)

    def test_missing_pytest_directory_suggests_correct_path(self):
        rc, out = self.commit(message("python3 -m pytest tests"), "red.txt")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("pkg/tests", out)

    def commit_go(self, command):
        Path(self.wt, "pkg/tests/x_test.go").write_text("package tests\n", encoding="utf-8")
        self.git(self.wt, "add", "pkg/tests/x_test.go")
        text = message(command).replace("ERROR: test_commit_tdd (unittest.loader._FailedTest)", "--- FAIL: TestX (0.00s)")
        return self.commit(text, "red.txt")

    def test_missing_go_package_suggests_correct_path(self):
        rc, out = self.commit_go("go test ./tests")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("pkg/tests", out)

    def test_refusal_creates_no_commit(self):
        before = self.git(self.wt, "rev-parse", "HEAD")
        rc, out = self.commit(message(LOCAL), "red.txt")
        self.assertEqual(self.git(self.wt, "rev-parse", "HEAD"), before)
        self.assertEqual((rc, json.loads(out.splitlines()[0])["status"]), (2, "refused"))

    def test_root_path_is_valid(self):
        rc, out = self.commit(message(ROOT), "red.txt")
        self.assertEqual(rc, 0, out)

    def test_cd_path_is_valid(self):
        rc, out = self.commit(message(PREFIXED), "red.txt")
        self.assertEqual(rc, 0, out)

    def test_pytest_paths_are_valid(self):
        rc, out = self.commit(message(
            "python3 -m pytest pkg/tests/test_x.py",
            "python3 -m pytest pkg/tests/test_x.py::X::test_x",
            "cd pkg && python3 -m pytest tests",
        ), "red.txt")
        self.assertEqual(rc, 0, out)

    def test_go_root_package_is_valid(self):
        rc, out = self.commit_go("go test ./pkg/tests")
        self.assertEqual(rc, 0, out)

    def test_go_recursive_package_is_valid(self):
        rc, out = self.commit_go("go test ./...")
        self.assertEqual(rc, 0, out)

    def test_go_cd_package_is_valid(self):
        rc, out = self.commit_go("cd pkg && go test ./tests")
        self.assertEqual(rc, 0, out)

    def lint(self):
        return subprocess.run(
            [sys.executable, "-I", str(LINT), "--range", "origin/agent..HEAD"],
            cwd=self.wt, env=self.env, capture_output=True, text=True,
        ).returncode

    def test_range_rejects_unchanged_unittest_file(self):
        self.git(self.wt, "commit", "-qm", message(ROOT, "cd other && python3 -m unittest tests/test_x.py"))
        self.assertEqual(self.lint(), 1)

    def test_range_rejects_missing_pytest_directory(self):
        self.git(self.wt, "commit", "-qm", message(ROOT, "python3 -m pytest tests/test_x.py"))
        self.assertEqual(self.lint(), 1)

    def test_range_rejects_directory_added_only_in_later_commit(self):
        self.git(self.wt, "commit", "-qm", message(LOCAL))
        self.stage("tests")
        self.git(self.wt, "commit", "-qm", message(LOCAL))
        self.assertEqual(self.lint(), 1)

    def test_range_rejects_existing_directory_without_changed_test(self):
        self.git(self.wt, "commit", "-qm", message("cd other && " + LOCAL))
        self.assertEqual(self.lint(), 1)

    def test_range_accepts_directory_removed_after_red(self):
        self.git(self.wt, "commit", "-qm", message(PREFIXED))
        self.git(self.wt, "rm", "-qr", "pkg")
        self.git(self.wt, "commit", "-qm", "test(x): premise — 移除舊案例（#303）\n\n原因：需求已撤回")
        self.assertEqual(self.lint(), 0)
