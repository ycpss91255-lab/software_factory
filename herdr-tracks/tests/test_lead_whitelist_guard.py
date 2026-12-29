import json
import unittest
from pathlib import Path

import _paths
from test_lead_whitelist_flow import CHECKS, real_change
from test_lead_run import GOOD_BUILD, make, ok
from test_red_by_tester_chain import CHAIN, RecordsIO, chain_drive, names

CATEGORY = "strengthen_tests"


class LeadWhitelistGuard(unittest.TestCase):
    def run_lead(self, respond=None, comment=None, policy_text=None, scenario="valid"):
        checks = CHECKS
        evidence = {key: dict(command=f"verify {key}", result=f"result-{key}", passed=True) for key in checks}
        if respond:
            rc, out = respond(evidence)
        root = Path(_paths.tmpdir())
        extra = {}
        if policy_text is not None:
            extra["policy_file"] = str(root / "policy.toml")
            Path(extra["policy_file"]).write_text(policy_text, encoding="utf-8")
        io = RecordsIO()
        io.comment = comment or (lambda issue, body: "https://example.test/c/1")
        wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none",
                     blockers=["standards-r1 要求以真實路徑取代內部 mock"])
        first = dict(wrong, blockers=["測試前提缺少暫存目錄"])
        drive = chain_drive(builder=[ok(first), ok(wrong), ok(GOOD_BUILD)])
        runner, drive, _ = make(str(root), drive=drive, resolved=CHAIN, io=io, **extra)
        shell = runner.sh

        def run(argv, timeout=None):
            if "lead_decision.py" in [Path(str(arg)).name for arg in argv]:
                return rc, out
            return shell(argv, timeout=timeout)

        if respond:
            runner.sh = run
        else:
            real_change(self, runner, scenario)
        result = runner.verify(7)
        self.writers = sum("test-writer" in name for name in names(drive))
        return result, names(drive).count("i7-codex-builder")

    def assert_continues(self, writers=4, **kw):
        result, builds = self.run_lead(**kw)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(builds, 3)
        self.assertEqual(self.writers, writers)

    def assert_escalates(self, **kw):
        result, builds = self.run_lead(**kw)
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertEqual(builds, 2)

    def test_inconsistent_script_answer_escalates(self):
        self.assert_continues()

        def answer(rc, change):
            def respond(evidence):
                change(evidence)
                return rc, json.dumps(dict(category=CATEGORY, allowed=True, checks=evidence))
            return respond

        first = CHECKS[0]
        for respond in (answer(1, lambda e: None), answer(0, lambda e: e[first].update(passed=False)),
                        answer(0, lambda e: e.pop(first)), lambda e: (0, "Traceback: boom")):
            self.assert_escalates(respond=respond)

    def test_unrecorded_decision_does_not_continue(self):
        self.assert_continues()

        def refuse(issue, body):
            if "[decision:lead-" in body:
                raise RuntimeError("comment failed")
            return "https://example.test/c/1"

        self.assert_escalates(comment=refuse)

    def test_workspace_policy_missing_or_broken_escalates(self):
        rule = dict(script="lead_decision.py", checks=CHECKS)

        def section(name):
            return (f"version = 1\n[lead_whitelist.{name}]\nscript = {json.dumps(rule['script'])}\n"
                    f"checks = {json.dumps(rule['checks'])}\n")

        self.assert_continues(policy_text=section(CATEGORY))
        for text in ("version = 1\n", section("stash_builder"), "version = 1\n[lead_whitelist",
                     f"version = 1\n[lead_whitelist.{CATEGORY}]\nchecks = []\n"):
            self.assert_escalates(policy_text=text)

    def test_replay_must_cover_current_worktree(self):
        self.assert_continues()
        self.assert_continues(writers=6, scenario="dirty")
        for scenario in ("branch", "unpaired", "failing"):
            with self.subTest(scenario=scenario):
                self.assert_escalates(scenario=scenario)


if __name__ == "__main__":
    unittest.main()
