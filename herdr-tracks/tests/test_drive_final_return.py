import io
import json
import re
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
from fake_herdr import idle_pane
import herdr_drive
import lead_run
import test_lead_needs_decision as decisions
from idle_screens import COMPOSER


def fix(issue, value="none"):
    return dict(issue=issue, needs_decision=value)


class FinalReturnTest(unittest.TestCase):
    def test_unusable_fixes_escalate_summary_after_one_rewrite(self):
        for items in ([], [fix(" ", "scope"), fix("\t")]):
            with self.subTest(items=items):
                result, prompts = self.drive(items, ["full_suite"] * len(items))
                self.assertEqual(len(prompts), 2)
                self.assertIn("重寫", prompts[1])
                self.assert_summary(result)

    def test_final_object_dispatches_only_actionable_issue(self):
        items = [fix("  ", "scope"), fix("補上空值檢查")]
        result, prompts = self.drive(items, ["defect", "defect"])
        self.assertEqual(len(prompts), 1)
        case = decisions.NeedsDecisionTest()
        code = case.run_lead(decisions.FIRST, resolved=decisions.TWO, finals=[result])
        self.assertEqual(code, 0)
        self.assertEqual(case.fixes("補上空值檢查"), 1)

    def drive(self, fixes, reasons, rewritten_reasons=None, restart=False, unwritten=False):
        box = Path(_paths.tmpdir())
        task, schema = box / "task.md", box / "schema.json"
        task.write_text("最後把關", encoding="utf-8")
        schema.write_text(json.dumps(lead_run.FINAL_SCHEMA), encoding="utf-8")
        argv = ["herdr_drive.py", "--name", "final", "--task-file", str(task), "--schema-file",
                str(schema), "--box", str(box), "--use-pane", "p", "--max-fixes", str(1 + unwritten), "--gh-user", "tester"]
        prompts = []
        active = False
        run = subprocess.run

        def herdr(command, **kwargs):
            nonlocal active
            if command[0] == "git":
                return run(command, **kwargs)
            self.assertEqual(command[0], "herdr")
            args = tuple(command[1:])
            if args[:2] == ("agent", "get") and not active:
                return subprocess.CompletedProcess(command, 1, "", "agent not found")
            if args[:2] == ("agent", "start"):
                active = True
            if args[:2] == ("agent", "read"):
                return subprocess.CompletedProcess(command, 0, COMPOSER["claude"], "")
            if args[:2] == ("pane", "process-info"):
                return subprocess.CompletedProcess(command, 0, json.dumps(idle_pane()), "")
            if args[0] == "pane":
                return subprocess.CompletedProcess(command, 0, '{"result": {}}', "")
            if args[:2] == ("agent", "wait") and not active:
                return subprocess.CompletedProcess(command, 1, "", "timeout")
            if args[:2] == ("agent", "prompt"):
                message = next(arg for arg in args if ".result.json" in arg)
                prompts.append(message)
                if (restart or unwritten) and len(prompts) == 2:
                    active = not restart
                    return subprocess.CompletedProcess(command, 0, '{"result": {}}', "")
                path = Path(re.search(r"\S+\.result\.json", message)[0])
                result = dict(verdict="fixes", summary="缺少驗收證據", fixes=fixes, return_reasons=reasons)
                if len(prompts) > 1 and rewritten_reasons is not None:
                    result["return_reasons"] = rewritten_reasons
                path.write_text(json.dumps(result), encoding="utf-8")
            reply = {"result": {"agent": {"agent_status": "idle", "pane_id": "p"}}}
            return subprocess.CompletedProcess(command, 0, json.dumps(reply), "")

        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(subprocess, "run", side_effect=herdr), \
                mock.patch.object(herdr_drive.time, "sleep"), redirect_stdout(out):
            if restart:
                with self.assertRaises(SystemExit) as pending:
                    herdr_drive.main()
                self.assertEqual(pending.exception.code, 5, out.getvalue())
                out.seek(0)
                out.truncate()
            with self.assertRaises(SystemExit) as exit_info:
                herdr_drive.main()
        self.assertEqual(exit_info.exception.code, 0, out.getvalue())
        return json.loads(out.getvalue())["result"], prompts

    def test_restart_before_rewrite_resends_task(self):
        result, prompts = self.drive([fix("落後"), fix("測試失敗")], ["behind_base"],
                                     rewritten_reasons=["behind_base", "full_suite"], restart=True)
        self.assertIn("重寫", prompts[1])
        self.assertEqual(len(prompts), 3)
        self.assertEqual(prompts[2], prompts[0])
        self.assertEqual(result["return_reasons"], ["behind_base", "full_suite"])

    def test_idle_without_rewrite_does_not_accept_old_result(self):
        result, prompts = self.drive([fix("落後"), fix("測試失敗")], ["behind_base"],
                                     rewritten_reasons=["behind_base", "full_suite"], unwritten=True)
        self.assertEqual(len(prompts), 3)
        self.assertIn("重寫", prompts[2])
        self.assertEqual(result["return_reasons"], ["behind_base", "full_suite"])

    def test_object_reason_requires_one_rewrite(self):
        result, prompts = self.drive([fix("缺少案例")], [{}], rewritten_reasons=["defect"])
        self.assertEqual(len(prompts), 2)
        self.assertIn("重寫", prompts[1])
        self.assertEqual(result["fixes"], [fix("缺少案例")])
        self.assertEqual(result["return_reasons"], ["defect"])

    def assert_summary(self, result):
        self.assertEqual(result["return_reasons"], ["defect"])
        case = decisions.NeedsDecisionTest()
        code = case.run_lead(decisions.FIRST, resolved=decisions.TWO, finals=[result])
        self.assertEqual(code, 2)
        self.assertEqual(case.fixes("缺少驗收證據"), 0)
        self.assertIn("缺少驗收證據（needs_decision=缺少欄位）", case.io.issue_comments(7)[-1])

    def test_empty_fixes_keeps_summary_as_one_defect(self):
        for reasons in ([], ["behind_base"]):
            with self.subTest(reasons=reasons):
                result, _ = self.drive([], reasons)
                self.assert_summary(result)

    def test_blank_fixes_keep_summary_as_one_defect(self):
        result, _ = self.drive([fix(" \t ")], ["behind_base"])
        self.assert_summary(result)

    def test_repeated_mismatch_keeps_all_fixes_as_defects(self):
        fixes = [fix("落後主線"), fix("測試失敗"), fix("缺少案例", "scope")]
        result, prompts = self.drive(fixes, ["behind_base", "full_suite"])
        self.assertEqual(len(prompts), 2)
        self.assertIn("重寫", prompts[1])
        self.assertEqual(result["fixes"], fixes)
        self.assertEqual(result["return_reasons"], ["defect"] * 3)
