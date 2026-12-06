import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import ghscan  # noqa: E402
import preflight  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, ".."))


def lines(res):
    return [r[1] for r in res]


class PyTest(unittest.TestCase):
    def test_call_without_account_is_flagged(self):
        res = ghscan.scan_text('rc, out, _ = run(["gh", "repo", "view", repo])\n', "py")
        self.assertEqual(lines(res), [1])

    def test_call_with_env_token_passes(self):
        self.assertEqual(ghscan.scan_text('run(["gh", *a], env={"GH_TOKEN": tok})\n', "py"), [])

    def test_auth_token_with_user_passes(self):
        self.assertEqual(ghscan.scan_text('run(["gh", "auth", "token", "--user", acct])\n', "py"), [])

    def test_non_call_mentions_pass(self):
        src = 'if which("gh"):\n    need = {"git", "gh"}\n    msg = f"請 {a} 執行 gh repo fork {r}"\n'
        self.assertEqual(ghscan.scan_text(src, "py"), [])


class MdTest(unittest.TestCase):
    def test_fenced_call_without_account_flagged_with_line_number(self):
        md = "說明\n```\ngh api repos/o/r/issues/1\n```\n"
        self.assertEqual(lines(ghscan.scan_text(md, "md")), [3])

    def test_fenced_call_with_token_passes(self):
        md = "```\nGH_TOKEN=$(gh auth token --user <acct>) gh api repos/o/r\n```\n"
        self.assertEqual(ghscan.scan_text(md, "md"), [])

    def test_inline_prose_not_checked(self):
        self.assertEqual(ghscan.scan_text("請用 `gh pr merge --merge` 合併\n", "md"), [])

    def test_subshell_call_in_fence_flagged(self):
        md = "```\ncid=$(gh api repos/o/r/issues/2 --jq .id)\n```\n"
        self.assertEqual(lines(ghscan.scan_text(md, "md")), [2])

    def test_auth_and_version_whitelisted(self):
        md = "```\ngh auth status\ngh --version\ngh auth token --user a\n```\n"
        self.assertEqual(ghscan.scan_text(md, "md"), [])


class JsTest(unittest.TestCase):
    def test_line_start_command_flagged(self):
        self.assertEqual(lines(ghscan.scan_text("說明\n  gh pr view 3\n", "js")), [2])

    def test_prose_mention_passes(self):
        self.assertEqual(ghscan.scan_text("完成後以 gh pr review --comment 送出\n", "js"), [])

    def test_token_prefixed_passes(self):
        self.assertEqual(ghscan.scan_text("  GH_TOKEN=$(gh auth token --user x) gh pr view 3\n", "js"), [])


class TreeTest(unittest.TestCase):
    def test_scan_tree_reports_path_and_skips_tests_dir(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "tools"))
            os.makedirs(os.path.join(d, "tests"))
            open(os.path.join(d, "tools", "a.py"), "w").write('run(["gh", "pr", "list"])\n')
            open(os.path.join(d, "tests", "t.py"), "w").write('run(["gh", "pr", "list"])\n')
            res = ghscan.scan_tree(d)
        self.assertEqual([(os.path.basename(p), n) for p, n, _ in res], [("a.py", 1)])

    def test_repo_itself_has_no_violations(self):
        res = ghscan.scan_tree(ROOT)
        self.assertEqual(res, [], "\n".join(f"{p}:{n}: {t.strip()}" for p, n, t in res))

    def test_default_scan_covers_skills_moved_to_agents_dir(self):
        """skill 文件搬到 repo 的 .agents/skills（#388）後仍在預設掃描範圍內，且沒有違規。"""
        roots = [os.path.realpath(r) for r in ghscan.default_roots()]
        skills = os.path.realpath(os.path.join(ROOT, "..", ".agents", "skills"))
        self.assertIn(skills, roots)
        self.assertTrue(os.path.isfile(os.path.join(skills, "tdd-workflow", "SKILL.md")))
        res = ghscan.scan_default()
        self.assertEqual(res, [], "\n".join(f"{p}:{n}: {t.strip()}" for p, n, t in res))


class PreflightRowTest(unittest.TestCase):
    def _row(self, scan):
        rows = preflight.collect({}, run=lambda *a, **k: (0, "", ""), which=lambda c: "/bin/" + c, scan_root=scan)
        return [r for r in rows if r[1] == "gh 呼叫皆帶明確帳號"]

    def test_row_passes_on_clean_tree(self):
        with tempfile.TemporaryDirectory() as d:
            r = self._row(d)
        self.assertEqual(len(r), 1)
        self.assertTrue(r[0][0])

    def test_row_fails_with_location_and_fix(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "x.py"), "w").write('run(["gh", "pr", "list"])\n')
            r = self._row(d)
        self.assertFalse(r[0][0])
        self.assertIn("x.py:1", r[0][2])
        self.assertIn("GH_TOKEN", r[0][3])


if __name__ == "__main__":
    unittest.main()
