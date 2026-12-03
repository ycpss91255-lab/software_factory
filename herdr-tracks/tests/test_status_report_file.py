"""狀態表讀 lead 最終回報並寫入狀態檔（#206）：不依賴已關閉的 agent 畫面。以假 herdr 與臨時目錄測試。"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import coordinator  # noqa: E402
import lead_run  # noqa: E402

URL = "https://example.invalid/o/r/issues/7#issuecomment-9"


class FakeHerdr:
    def __init__(self, agents=None, read_out=None):
        self.agents, self.read_out = agents or [], read_out
        self.calls = []

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        if argv[:2] == ["agent", "list"]:
            return 0, json.dumps({"result": {"agents": self.agents}})
        if argv[:2] == ["agent", "read"]:
            return (0, self.read_out) if self.read_out is not None else (1, "agent_not_found")
        return 0, "{}"


def lead(status, n=7):
    return {"name": f"i{n}-claude-lead", "pane_id": "p1", "tab_id": "t1", "agent_status": status}


def running(n=7, now=100):
    t = coordinator.StatusTable()
    t.dispatched(n, now)
    return t


class ReportFileHelperTest(unittest.TestCase):
    def test_write_then_read_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = lead_run.report_path(d, 7)
            lead_run.write_report(p, f"done #7 {URL}")
            self.assertEqual(coordinator.read_report_file(p, 7), f"done #7 {URL}")

    def test_missing_file_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(coordinator.read_report_file(os.path.join(d, "nope.report"), 7))

    def test_other_issue_or_garbage_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.report")
            with open(p, "w", encoding="utf-8") as f:
                f.write(f"done #8 {URL}\n")
            self.assertIsNone(coordinator.read_report_file(p, 7))
            with open(p, "w", encoding="utf-8") as f:
                f.write("隨便什麼\n")
            self.assertIsNone(coordinator.read_report_file(p, 7))

    def test_report_path_is_per_issue_under_dir(self):
        self.assertTrue(lead_run.report_path("/x/box", 7).endswith("lead-7.report"))
        self.assertNotEqual(lead_run.report_path("/x/box", 7), lead_run.report_path("/x/box", 8))


class RefreshFromFileTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.path = os.path.join(self.d.name, "lead-7.report")

    def _write(self, line):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(line + "\n")

    def test_alive_done_agent_but_blocked_report_file(self):
        """agent 狀態是 done，但回報檔寫 blocked：以回報為準，狀態是被擋。"""
        self._write(f"blocked #7 {URL}")
        t = running()
        r = coordinator.refresh(7, FakeHerdr(agents=[lead("done")]), None, t, 200, report_file=self.path)
        self.assertEqual(r, "reported")
        self.assertEqual(t.rows[7]["state"], "被擋")

    def test_agent_closed_state_file_present(self):
        """agent 已被關閉（agent_not_found），狀態檔仍讀得到最終回報。"""
        self._write(f"done #7 {URL}")
        t = running()
        h = FakeHerdr(agents=[], read_out=None)
        self.assertEqual(coordinator.refresh(7, h, None, t, 200, report_file=self.path), "reported")
        self.assertEqual(t.rows[7]["state"], "完成")
        self.assertEqual(t.rows[7]["handoff_url"], URL)

    def test_file_takes_precedence_without_touching_herdr(self):
        self._write(f"needs-decision #7 {URL}")
        t = running()
        h = FakeHerdr(agents=[lead("working")])
        self.assertEqual(coordinator.refresh(7, h, None, t, 200, report_file=self.path), "reported")
        self.assertEqual(t.rows[7]["state"], "需要決定")
        self.assertEqual(h.calls, [])

    def test_no_file_alive_working_follows_agent(self):
        t = running()
        self.assertEqual(coordinator.refresh(7, FakeHerdr(agents=[lead("working")]), None, t, 200, report_file=self.path), "alive")
        self.assertEqual(t.rows[7]["state"], "進行中")

    def test_no_file_alive_idle_reads_pane_report(self):
        """agent 還在但已閒置，檔案沒有：讀 pane 最後的回報行。"""
        t = running()
        h = FakeHerdr(agents=[lead("idle")], read_out=f"x\nblocked #7 {URL}\n")
        self.assertEqual(coordinator.refresh(7, h, None, t, 200, report_file=self.path), "reported")
        self.assertEqual(t.rows[7]["state"], "被擋")

    def test_no_file_no_agent_no_report_is_abnormal(self):
        t = running()
        self.assertEqual(coordinator.refresh(7, FakeHerdr(agents=[]), None, t, 200, report_file=self.path), "abnormal")
        self.assertEqual(t.rows[7]["state"], "疑似異常")

    def test_not_live_state_is_skipped(self):
        self._write(f"blocked #7 {URL}")
        t = running()
        t.on_report(f"done #7 {URL}", 150)
        self.assertEqual(coordinator.refresh(7, FakeHerdr(), None, t, 200, report_file=self.path), "skipped")
        self.assertEqual(t.rows[7]["state"], "完成")

    def test_never_reads_issue_body_or_pr_diff(self):
        self._write(f"done #7 {URL}")
        h = FakeHerdr(agents=[lead("idle")])
        coordinator.refresh(7, h, None, running(), 200, report_file=self.path)
        for argv in h.calls:
            self.assertEqual(argv[0], "agent")
            self.assertNotIn("gh", argv)


class CliReportDirTest(unittest.TestCase):
    def test_status_refresh_uses_report_dir_default_next_to_state(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "state.json")
            t = running()
            t.save(state)
            os.makedirs(os.path.join(d, "reports"))
            with open(os.path.join(d, "reports", "lead-7.report"), "w", encoding="utf-8") as f:
                f.write(f"done #7 {URL}\n")
            h = FakeHerdr(agents=[])
            out = io.StringIO()
            with redirect_stdout(out):
                rc = coordinator.main(["status", "--state", state, "--refresh"], run=h, now=300)
            self.assertEqual(rc, 0)
            self.assertIn("完成", out.getvalue())
            self.assertEqual(coordinator.StatusTable.load(state).rows[7]["state"], "完成")

    def test_watch_failure_falls_back_to_report_file(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "state.json")
            running().save(state)
            os.makedirs(os.path.join(d, "reports"))
            with open(os.path.join(d, "reports", "lead-7.report"), "w", encoding="utf-8") as f:
                f.write(f"blocked #7 {URL}\n")
            out = io.StringIO()
            with redirect_stdout(out):
                coordinator.main(["watch", "--issue", "7", "--state", state], run=FakeHerdr(agents=[]), now=300)
            self.assertEqual(coordinator.StatusTable.load(state).rows[7]["state"], "被擋")

    def test_dispatch_command_passes_report_file(self):
        cmd = coordinator.lead_run_command("/c.toml", 7, "s", "/ws", "/ws/src", report_file="/s/reports/lead-7.report")
        self.assertIn("--report-file /s/reports/lead-7.report", cmd)
        self.assertNotIn("--report-file", coordinator.lead_run_command("/c.toml", 7, "s", "/ws", "/ws/src"))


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
