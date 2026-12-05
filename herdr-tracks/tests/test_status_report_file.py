"""lead_run 把最終回報行寫入本機記錄檔（#206）。#371 起 coordinator 不再讀它（狀態以 forge 為準，見 test_forge_source）；
這裡只測 lead_run 的寫檔行為。"""
import os
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import lead_run  # noqa: E402

URL = "https://example.invalid/o/r/issues/7#issuecomment-9"


class ReportFileHelperTest(unittest.TestCase):
    def test_report_path_is_per_issue_under_dir(self):
        self.assertTrue(lead_run.report_path("/x/box", 7).endswith("lead-7.report"))
        self.assertNotEqual(lead_run.report_path("/x/box", 7), lead_run.report_path("/x/box", 8))


class LeadRunWritesReportTest(unittest.TestCase):
    def test_main_writes_report_file_and_prints_line(self):
        with tempfile.TemporaryDirectory() as d:
            rf = os.path.join(d, "r", "lead-7.report")
            line = f"done #7 {URL}"

            class Fake:
                def __init__(self, *a, **k):
                    pass

            res = {"status": "done", "report": line}
            lead_run.emit_result(res, rf)
            with open(rf, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), line)

    def test_waiting_result_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            rf = os.path.join(d, "lead-7.report")
            lead_run.emit_result({"status": "waiting"}, rf)
            self.assertFalse(os.path.exists(rf))


if __name__ == "__main__":
    unittest.main()
