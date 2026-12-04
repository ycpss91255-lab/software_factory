"""建立前格式檢查接進流程（#228）：lead 啟動前檢查 issue 內文、builder 開 PR 前檢查描述、政策放行檢查指令。"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402
from test_workflow import ACCTS, HARNESS, SCRIPT, base_args, steps  # noqa: E402

SEAMS_ONLY = "## Test seams\n- 介面X｜抓得到：A｜抓不到：B\n"
FORM_RENDERED = ("### 任務目標\n\n做 demo\n\n### 內容\n\n新增 demo\n\n### Test seams\n\n- 介面X｜抓得到：A｜抓不到：B\n\n"
                 "### 驗收標準\n\n- [ ] demo 可用\n\n### 相關\n\n- 上層：#1\n")


class LeadIssueGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def drive(self):
        d = tlr.FakeDrive()
        d.on("builder", tlr.ok(tlr.GOOD_BUILD))
        d.on("review-spec", tlr.ok(tlr.finding("spec")))
        d.on("review-standards", tlr.ok(tlr.finding("standards")))
        d.on("tester", tlr.ok(tlr.finding("tester")))
        return d

    def test_incomplete_issue_escalates_before_builder_with_missing_sections(self):
        r, d, _ = tlr.make(self.tmp, drive=self.drive(), io=tlr.FakeIO(body=SEAMS_ONLY))
        res = r.verify(7)
        self.assertEqual(res.get("decision", {}).get("kind"), "scope_change")
        q = res.get("decision", {}).get("question", "")
        for needle in ("驗收標準", "相關", "issue.md", "body_lint.py"):
            self.assertIn(needle, q, needle)
        self.assertEqual(d.calls, [])

    def test_form_rendered_issue_passes_the_gate(self):
        r, d, _ = tlr.make(self.tmp, drive=self.drive(), io=tlr.FakeIO(body=FORM_RENDERED))
        res = r.verify(7)
        self.assertNotIn("decision", res)
        self.assertTrue(d.calls)

    def test_no_behavior_issue_skips_the_gate(self):
        r, d, _ = tlr.make(self.tmp, drive=self.drive(), io=tlr.FakeIO(body="只改文件"), no_behavior=True)
        self.assertEqual(r.verify(7)["review"], "pass")


class BuilderPrLintTextTest(unittest.TestCase):
    def test_python_builder_task_runs_body_lint_before_pr(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        r, _, _ = tlr.make(tmp)
        t = r.build_task()
        self.assertIn("body_lint.py pr", t)
        self.assertIn("commit_lint.py", t)
        self.assertLess(t.index("body_lint.py pr"), t.index("gh pr create") if "gh pr create" in t else len(t))

    @unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
    def test_workflow_builder_task_runs_body_lint_before_pr(self):
        import json
        out = json.loads(subprocess.run(["node", HARNESS, SCRIPT, json.dumps(base_args(accounts=dict(ACCTS)))],
                                        capture_output=True, text=True).stdout)
        self.assertIn("body_lint.py pr", steps(out)["i7-claude-supervisor"]["task"])


class PolicyAllowsLintTest(unittest.TestCase):
    CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}

    def d(self, cmd, role="builder"):
        return policy.decide_command(policy.load(), role, cmd, self.CTX, self.CTX["worktree"])

    def test_lint_commands_allowed_for_agent_roles(self):
        for role in ("builder", "lead", "tester", "reviewer"):
            for cmd in ("python3 -I /s/herdr-tracks/gates/body_lint.py pr /w/demo_ws/.box/pr.md",
                        "python3 -I /s/herdr-tracks/gates/body_lint.py issue /w/demo_ws/.box/i.md --kind bug",
                        "python3 -I /s/herdr-tracks/gates/commit_lint.py --repo . --range origin/agent..HEAD"):
                self.assertEqual(self.d(cmd, role)[0], "allow", (role, cmd))

    def test_other_gate_scripts_and_box_scripts_still_not_allowed(self):
        self.assertNotEqual(self.d("python3 -I /s/herdr-tracks/gates/evil.py")[0], "allow")
        self.assertEqual(self.d("python3 .box/x.py")[0], "deny")


if __name__ == "__main__":
    unittest.main()
