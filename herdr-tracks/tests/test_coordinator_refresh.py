"""coordinator 狀態表隨 lead 結束更新（#187、#371）：結論只來自 forge（注入的假 forge），herdr 的 lead 狀態只判斷
進行中與異常；lead 畫面上的回報行不再採信。以假 herdr 測試。"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402

URL = "https://example.invalid/o/r/issues/7#issuecomment-9"


class FakeHerdr:
    """agent list／agent read／agent wait 的假 herdr；記下所有 argv 供檢查。"""

    def __init__(self, agents=None, read_out=None, read_rc=0, list_rc=0, wait=None):
        self.agents, self.read_out, self.read_rc, self.list_rc, self.wait = agents or [], read_out, read_rc, list_rc, wait
        self.calls = []

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        if argv[:2] == ["agent", "list"]:
            return self.list_rc, json.dumps({"result": {"agents": self.agents}}) if self.list_rc == 0 else "boom"
        if argv[:2] == ["agent", "read"]:
            return self.read_rc, self.read_out or ""
        if argv[:2] == ["agent", "wait"]:
            return self.wait if self.wait else (1, "gone")
        return 0, "{}"


def lead(status, n=7):
    return {"name": f"i{n}-claude-lead", "pane_id": "p1", "tab_id": "t1", "agent_status": status}


def table_running(n=7, now=100):
    t = coordinator.StatusTable()
    t.dispatched(n, now)
    return t


def forge(kind):
    return lambda n: {"kind": kind, "handoff_url": URL if kind else None, "pr": None, "pr_state": None}


class RefreshTest(unittest.TestCase):
    def test_alive_lead_follows_agent_status(self):
        t = table_running()
        self.assertEqual(coordinator.refresh(7, FakeHerdr(agents=[lead("blocked")]), None, t, 200), "alive")
        self.assertEqual(t.rows[7]["state"], "被擋")

    def test_gone_lead_with_forge_done_marks_done(self):
        t = table_running()
        h = FakeHerdr(agents=[], read_out="工作中…\n")
        self.assertEqual(coordinator.refresh(7, h, None, t, 200, forge=forge("done")), "reported")
        self.assertEqual(t.rows[7]["state"], "完成")
        self.assertEqual(t.rows[7]["handoff_url"], URL)
        self.assertEqual(t.pop_notification(), f"#7 完成 {URL}")

    def test_gone_lead_with_forge_escalation_labels(self):
        for kind, state in (("ready-for-human", coordinator.NEEDS_HUMAN), ("needs-decision", "需要決定")):
            t = table_running()
            coordinator.refresh(7, FakeHerdr(), None, t, 200, forge=forge(kind))
            self.assertEqual(t.rows[7]["state"], state)

    def test_gone_lead_without_report_is_flagged_abnormal_once(self):
        t = table_running()
        h = FakeHerdr(agents=[], read_rc=1)
        self.assertEqual(coordinator.refresh(7, h, None, t, 200), "abnormal")
        self.assertEqual(t.rows[7]["state"], "疑似異常")
        self.assertEqual(t.pop_notification(), "#7 疑似異常")
        coordinator.refresh(7, h, None, t, 300)   # 再刷新不重複通知
        self.assertIsNone(t.pop_notification())

    def test_report_for_another_issue_is_ignored(self):
        t = table_running()
        coordinator.refresh(7, FakeHerdr(read_out=f"done #8 {URL}"), None, t, 200)
        self.assertEqual(t.rows[7]["state"], "疑似異常")

    def test_screen_report_line_is_not_trusted(self):
        t = table_running()
        coordinator.refresh(7, FakeHerdr(read_out=f"blocked #7 {URL}\ndone #7 {URL}\n"), None, t, 200, forge=forge(None))
        self.assertEqual(t.rows[7]["state"], "疑似異常")

    def test_unknown_when_herdr_unreachable(self):
        t = table_running()
        self.assertEqual(coordinator.refresh(7, FakeHerdr(list_rc=1), None, t, 200), "unknown")
        self.assertEqual(t.rows[7]["state"], "進行中")
        self.assertIsNone(t.pop_notification())

    def test_terminal_states_are_not_touched(self):
        for done in ("完成", "需要決定"):
            t = coordinator.StatusTable()
            t._set(7, done, 100, URL)
            t.pop_notification()
            h = FakeHerdr(agents=[])
            self.assertEqual(coordinator.refresh(7, h, None, t, 200), "skipped")
            self.assertEqual(t.rows[7]["state"], done)
            self.assertEqual(h.calls, [])

    def test_machine_is_forwarded(self):
        h = FakeHerdr(agents=[lead("working")])
        coordinator.refresh(7, h, "win", table_running(), 200)
        self.assertEqual(h.calls[0][:2], ["--machine", "win"])

    def test_only_agent_list_is_issued_no_screen_reads(self):
        h = FakeHerdr(agents=[], read_out=f"done #7 {URL}")
        coordinator.refresh(7, h, None, table_running(), 200, forge=forge(None))
        self.assertEqual(h.calls, [["agent", "list"]])


class CliTest(unittest.TestCase):
    def setUp(self):
        self.state = os.path.join(tempfile.mkdtemp(), "s.json")
        t = table_running()
        t.save(self.state)

    def cli(self, argv, **kw):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(argv, **kw)
        return rc, buf.getvalue()

    def test_status_refresh_updates_and_persists(self):
        h = FakeHerdr(agents=[])
        rc, out = self.cli(["status", "--state", self.state, "--refresh"], run=h, now=200, forge=forge("done"))
        self.assertEqual(rc, 0)
        self.assertIn("完成", out)
        self.assertIn(f"#7 完成 {URL}", out)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "完成")

    def test_status_without_refresh_does_not_call_herdr(self):
        h = FakeHerdr(agents=[])
        rc, out = self.cli(["status", "--state", self.state], run=h, now=200)
        self.assertEqual(rc, 0)
        self.assertEqual(h.calls, [])
        self.assertIn("進行中", out)

    def test_watch_refreshes_from_forge_when_wait_fails(self):
        h = FakeHerdr(agents=[], read_out=f"blocked #7 {URL}", wait=(1, "no such agent"))
        rc, out = self.cli(["watch", "--issue", "7", "--state", self.state], run=h, now=200, forge=forge("ready-for-human"))
        self.assertEqual(rc, 0)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], coordinator.NEEDS_HUMAN)

    def test_watch_keeps_existing_behavior_when_wait_succeeds(self):
        wait = (0, json.dumps({"result": {"agent": {"agent_status": "blocked"}}}))
        h = FakeHerdr(wait=wait)
        self.cli(["watch", "--issue", "7", "--state", self.state], run=h, now=200)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "被擋")
        self.assertFalse([c for c in h.calls if c[:2] == ["agent", "list"]])

    def test_abnormal_state_survives_save_and_load(self):
        h = FakeHerdr(agents=[], read_rc=1)
        self.cli(["status", "--state", self.state, "--refresh"], run=h, now=200)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "疑似異常")


if __name__ == "__main__":
    unittest.main()
