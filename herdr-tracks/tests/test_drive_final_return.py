import io
import json
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import herdr_drive
import lead_run


class FinalReturnTest(unittest.TestCase):
    def drive(self, fixes, reasons, rewritten_reasons=None):
        box = Path(_paths.tmpdir())
        task, schema = box / "task.md", box / "schema.json"
        task.write_text("最後把關", encoding="utf-8")
        schema.write_text(json.dumps(lead_run.FINAL_SCHEMA), encoding="utf-8")
        argv = ["herdr_drive.py", "--name", "final", "--task-file", str(task), "--schema-file",
                str(schema), "--box", str(box), "--use-pane", "p", "--max-fixes", "1"]
        prompts = []

        def herdr(*args, **kwargs):
            if args[:2] == ("agent", "prompt"):
                message = next(arg for arg in args if ".result.json" in arg)
                prompts.append(message)
                path = Path(re.search(r"\S+\.result\.json", message)[0])
                result = dict(verdict="fixes", summary="缺少驗收證據", fixes=fixes, return_reasons=reasons)
                if len(prompts) > 1 and rewritten_reasons is not None:
                    result["return_reasons"] = rewritten_reasons
                path.write_text(json.dumps(result), encoding="utf-8")
            return {"result": {"agent": {"agent_status": "idle"}}}

        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(herdr_drive, "ensure_agent"), \
                mock.patch.object(herdr_drive, "herdr", side_effect=herdr), \
                mock.patch.object(herdr_drive.time, "sleep"), redirect_stdout(out), \
                self.assertRaises(SystemExit) as exit_info:
            herdr_drive.main()
        self.assertEqual(exit_info.exception.code, 0, out.getvalue())
        return json.loads(out.getvalue())["result"], prompts

    def test_object_reason_requires_one_rewrite(self):
        result, prompts = self.drive(["缺少案例"], [{}], rewritten_reasons=["defect"])
        self.assertEqual(len(prompts), 2)
        self.assertIn("重寫", prompts[1])
        self.assertEqual(result["fixes"], ["缺少案例"])
        self.assertEqual(result["return_reasons"], ["defect"])

    def test_empty_fixes_keeps_summary_as_one_defect(self):
        for reasons in ([], ["behind_base"]):
            with self.subTest(reasons=reasons):
                result, _ = self.drive([], reasons)
                self.assertEqual(result["fixes"], ["缺少驗收證據"])
                self.assertEqual(result["return_reasons"], ["defect"])

    def test_blank_fixes_keep_summary_as_one_defect(self):
        result, _ = self.drive([" \t "], ["behind_base"])
        self.assertEqual((result["fixes"], result["return_reasons"]), (["缺少驗收證據"], ["defect"]))

    def test_repeated_mismatch_keeps_all_fixes_as_defects(self):
        fixes = ["落後主線", "測試失敗", "缺少案例"]
        result, prompts = self.drive(fixes, ["behind_base", "full_suite"])
        self.assertEqual(len(prompts), 2)
        self.assertIn("重寫", prompts[1])
        self.assertEqual(result["fixes"], fixes)
        self.assertEqual(result["return_reasons"], ["defect"] * 3)
