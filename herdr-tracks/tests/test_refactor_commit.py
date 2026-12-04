"""REFACTOR commit：不新增獨立角色，改為第三種 commit；不得改變行為、不得改測試（#120）。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
try:
    import refactor_check as rc  # noqa: E402
except ImportError:  # 紅燈階段：模組尚未存在，個別測試會各自失敗
    rc = None
from test_workflow import HARNESS, SCRIPT, base_args, steps  # noqa: E402

AUTH = ["-c", "user.name=t", "-c", "user.email=1+t@users.noreply.github.com"]


def git(repo, *a):
    return subprocess.run(["git", "-C", repo, *AUTH, *a], capture_output=True, text=True, check=True).stdout.strip()


def commit(repo, subject, files):
    for path, text in files.items():
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", subject)
    return git(repo, "rev-parse", "HEAD")


class ClassifyTest(unittest.TestCase):
    def test_three_kinds(self):
        self.assertEqual(rc.classify("test(x): red — 缺少行為（#1）"), "red")
        self.assertEqual(rc.classify("feat(x): 實作行為（#1）"), "green")
        self.assertEqual(rc.classify("fix(x): 修正（#1）"), "green")
        self.assertEqual(rc.classify("refactor(x): （REFACTOR）抽出重複邏輯（#1）"), "refactor")

    def test_other_commits_are_not_classified(self):
        self.assertIsNone(rc.classify("docs(x): 文件（#1）"))
        self.assertIsNone(rc.classify("chore: 其他"))

    def test_refactor_marker_wins_over_type_prefix(self):
        self.assertEqual(rc.classify("feat(x): （REFACTOR）整理"), "refactor")

    def test_is_test_path(self):
        for p in ("tests/test_a.py", "herdr-tracks/tests/x.py", "src/foo_test.go", "web/a.test.js", "t/a.spec.ts", "tests/x.bats", "test_a.py"):
            self.assertTrue(rc.is_test_path(p), p)
        for p in ("src/a.py", "docs/tests.md.bak/readme.txt".replace("tests.md.bak", "guide"), "tools/latest.py"):
            self.assertFalse(rc.is_test_path(p), p)


class CheckRangeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        self.base = commit(self.repo, "chore: init", {"src/a.py": "x = 1\n", "tests/test_a.py": "assert True\n"})

    def tearDown(self):
        self.tmp.cleanup()

    def test_refactor_touching_only_source_passes(self):
        commit(self.repo, "refactor(x): （REFACTOR）改名（#1）", {"src/a.py": "y = 1\n"})
        self.assertEqual(rc.check_range(self.repo, f"{self.base}..HEAD"), [])

    def test_refactor_touching_test_file_fails(self):
        sha = commit(self.repo, "refactor(x): （REFACTOR）整理（#1）", {"src/a.py": "y = 1\n", "tests/test_a.py": "assert 1 == 1\n"})
        v = rc.check_range(self.repo, f"{self.base}..HEAD")
        self.assertEqual([x["sha"] for x in v], [sha])
        self.assertEqual(v[0]["files"], ["tests/test_a.py"])

    def test_red_and_green_commits_may_touch_tests(self):
        commit(self.repo, "test(x): red — 新行為（#1）", {"tests/test_b.py": "assert False\n"})
        commit(self.repo, "feat(x): 實作新行為（#1）", {"src/b.py": "z = 2\n", "tests/test_b.py": "assert True\n"})
        self.assertEqual(rc.check_range(self.repo, f"{self.base}..HEAD"), [])

    def test_only_refactor_commits_are_checked(self):
        commit(self.repo, "docs(x): 文件（#1）", {"tests/test_a.py": "assert True  # note\n"})
        self.assertEqual(rc.check_range(self.repo, f"{self.base}..HEAD"), [])

    def test_cli_exit_codes(self):
        tool = os.path.join(HERE, "..", "use", "refactor_check.py")
        commit(self.repo, "refactor(x): （REFACTOR）改名（#1）", {"src/a.py": "y = 1\n"})
        ok = subprocess.run([sys.executable, "-I", tool, "--repo", self.repo, f"{self.base}..HEAD"], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stdout)
        commit(self.repo, "refactor(x): （REFACTOR）又整理（#1）", {"tests/test_a.py": "assert 2 == 2\n"})
        bad = subprocess.run([sys.executable, "-I", tool, "--repo", self.repo, f"{self.base}..HEAD"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("tests/test_a.py", bad.stdout)


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class RefactorPromptTest(unittest.TestCase):
    def setUp(self):
        out = json.loads(subprocess.run(["node", HARNESS, SCRIPT, json.dumps(base_args())], capture_output=True, text=True).stdout)
        self.s = steps(out)

    def test_builder_rules_define_refactor_commit(self):
        task = self.s["i7-claude-supervisor"]["task"]
        self.assertIn("（REFACTOR）", task)
        self.assertIn("不得改變行為", task)
        self.assertIn("不得新增或修改測試的斷言", task)
        self.assertIn("大型整理另開 issue", task)

    def test_standards_reviewer_verifies_refactor_commits_with_tool(self):
        task = self.s["i7-claude-review-standards"]["task"]
        self.assertIn("refactor_check.py", task)
        self.assertIn("refactor 需求只提出", task)

    def test_no_separate_refactor_role_in_plan(self):
        self.assertFalse([n for n in self.s if "refactor" in n.lower()])


class RulesDocTest(unittest.TestCase):
    def test_rules_list_three_commit_kinds_and_limits(self):
        text = open(os.path.join(HERE, "..", "skills", "tdd-workflow", "references", "rules.md"), encoding="utf-8").read()
        for needle in ("（RED）", "（GREEN）", "（REFACTOR）", "不得改變行為", "不設獨立 refactor 角色"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
