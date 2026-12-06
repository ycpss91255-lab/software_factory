import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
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


GUARDED = (
    "import os\nimport subprocess\n\n\n"
    "def run_command(cmd):\n"
    "    env = os.environ.copy()\n"
    "    if cmd[0] == \"gh\":\n"
    "        if not env.get(\"GH_TOKEN\"):\n"
    "            raise ValueError(\"need token\")\n"
    "    return subprocess.run(cmd, env=env)\n\n\n"
    "def view(run=run_command):\n"
    "    return run([\"gh\", \"pr\", \"view\", \"1\"])\n"
)


class GuardedRunnerTest(unittest.TestCase):
    def test_module_whose_only_runner_requires_token_passes(self):
        self.assertEqual(ghscan.scan_text(GUARDED, "py"), [])

    def test_runner_that_does_not_raise_is_flagged(self):
        src = GUARDED.replace("raise ValueError(\"need token\")", "pass")
        self.assertEqual(lines(ghscan.scan_text(src, "py")), [14])

    def test_runner_without_gh_branch_is_flagged(self):
        src = GUARDED.replace("cmd[0] == \"gh\"", "cmd[0] == \"git\"")
        self.assertEqual(lines(ghscan.scan_text(src, "py")), [14])

    def test_second_subprocess_call_outside_runner_is_flagged(self):
        for extra in ("subprocess.run(cmd)", "subprocess.Popen(cmd)", "subprocess.check_output(cmd)",
                      "os.system(\"gh pr list\")", "os.execvp(\"gh\", cmd)"):
            with self.subTest(extra=extra):
                src = GUARDED + f"\n\ndef other(cmd):\n    return {extra}\n"
                self.assertEqual(lines(ghscan.scan_text(src, "py")), [14])

    def test_aliased_subprocess_outside_runner_is_flagged(self):
        src = GUARDED + "\n\nimport subprocess as sp\n\n\ndef other():\n    return sp.run([\"gh\", \"pr\", \"list\"])\n"
        self.assertEqual(lines(ghscan.scan_text(src, "py")), [14, 21])

    def test_gh_call_to_imported_runner_is_flagged(self):
        src = GUARDED + "\n\nfrom helpers import run_gh\n\n\ndef other():\n    return run_gh([\"gh\", \"pr\", \"list\"])\n"
        self.assertEqual(lines(ghscan.scan_text(src, "py")), [14, 21])

    def test_gh_call_without_account_and_no_runner_is_flagged(self):
        src = "import subprocess\n\n\ndef view():\n    return subprocess.run([\"gh\", \"pr\", \"view\", \"1\"])\n"
        self.assertEqual(lines(ghscan.scan_text(src, "py")), [5])


class CommentEvidenceTest(unittest.TestCase):
    def test_comment_only_account_claim_is_flagged(self):
        for claim in ("# GH_TOKEN", "# --user acct", "# env={\"GH_TOKEN\": t}"):
            with self.subTest(claim=claim):
                src = f'rc, out, _ = run(["gh", "repo", "view", repo])  {claim}\n'
                self.assertEqual(lines(ghscan.scan_text(src, "py")), [1])

    def test_comment_claim_in_multiline_call_is_flagged(self):
        src = 'require(\n    run, ["gh", "pr", "view", "1"],  # GH_TOKEN\n    "msg",\n)\n'
        self.assertEqual(lines(ghscan.scan_text(src, "py")), [2])

    def test_hash_inside_string_is_not_treated_as_comment(self):
        self.assertEqual(ghscan.scan_text('run(["gh", "api", "x#y"], env={"GH_TOKEN": t})\n', "py"), [])

    def test_untokenizable_source_still_ignores_comment(self):
        src = 'run(["gh", "pr", "list"])  # GH_TOKEN\nx = """\n'
        self.assertEqual(lines(ghscan.scan_text(src, "py")), [1])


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
