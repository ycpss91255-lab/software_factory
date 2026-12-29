import subprocess
import unittest
from pathlib import Path

import _paths
import policy
from test_accept_replay import IDENT
from test_lead_run import GOOD_BUILD, make, ok
from test_lead_whitelist_flow import CHECKS, real_change
from test_red_by_tester_chain import CHAIN, RecordsIO, chain_drive


class WorktreeBypass(unittest.TestCase):
    def test_default_policy_lists_every_required_check(self):
        common = ["scope", "gates", "reversible", "external_writes"]
        rules = policy.load()["lead_whitelist"]
        self.assertEqual({name: set(rule["checks"]) for name, rule in rules.items()},
                         {"strengthen_tests": set(CHECKS),
                          "stash_builder": {*common, "worktree", "restore", "no_push"}})

    def run_lead(self, edit):
        io = RecordsIO()
        comments = []
        io.comment = lambda issue, body: comments.append(body) or "https://example.test/c/1"
        wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=["內部 mock"],
                     needs_decision="none")
        first = dict(wrong, blockers=["測試前提缺少暫存目錄"])
        drive = chain_drive(builder=[ok(first), ok(wrong), ok(GOOD_BUILD)])
        runner, _, _ = make(_paths.tmpdir(), drive=drive, resolved=CHAIN, io=io)
        reports = real_change(self, runner, "valid")
        root = Path(runner.wt_path)
        if edit:
            path, change = edit
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(change(target.read_text() if target.exists() else ""), encoding="utf-8")
            message = "test(calc): premise — 調整（#1）\n\n原因：調整。"
            for argv in (["add", "-A"], ["commit", "-q", "-m", message]):
                subprocess.run(["git", *IDENT, *argv], cwd=root, check=True, capture_output=True)
        result = runner.verify(7)
        allowed = [report["allowed"] for report in reports]
        self.assertTrue(allowed)
        self.assertEqual(allowed, [False] * len(allowed) if edit else [True])
        return result, [body for body in comments if "[decision:lead-" in body and "strengthen_tests" in body]

    def test_real_worktree_bypasses_escalate_without_record(self):
        result, records = self.run_lead(None)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(records), 1)
        test = "tests/test_calc.py"
        for case, edit in (
            ("setattr", (test, lambda s: s + "\nsetattr(CalcTest.test_add, '__unittest_skip__', True)\n")),
            ("assertion", (test, lambda s: s.replace("        self.assertEqual(value, 3)\n", ""))),
            ("skip", (test, lambda s: s.replace("    def test_add", "    @unittest.skip('x')\n    def test_add"))),
            ("implementation", ("calc.py", lambda s: s.replace("a + b", "b + a"))),
            ("gate", (".github/workflows/ci.yml", lambda s: "on: push\n")),
        ):
            with self.subTest(case=case):
                result, records = self.run_lead(edit)
                self.assertEqual(result.get("reason"), "coordinator_decision", result)
                self.assertEqual(records, [])


if __name__ == "__main__":
    unittest.main()
