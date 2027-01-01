import os
import sys
import tempfile
import unittest

import json
import _paths  # noqa: F401
from fake_herdr import idle_pane
import coordinator  # noqa: E402
import report  # noqa: E402
from test_drive_login_screen import COMPOSER  # noqa: E402

URL = "https://example.invalid/org/repo/issues/7#issuecomment-1"
NOW = "2026-12-03T10:00:00Z"


class FakeHerdr:
    def __init__(self, status="working"):
        self.calls = []
        self.status = status

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv[:2] == ["agent", "get"]:
            return 0, '{"result":{"agent":{"agent_status":"%s"}}}' % self.status
        joined = " ".join(argv)
        if "pane process-info" in joined:
            return 0, json.dumps(idle_pane())
        if "tab list" in joined:
            return 0, '{"result":{"tabs":[]}}'
        if "tab create" in joined:
            return 0, '{"result":{"tab":{"tab_id":"t1"},"root_pane":{"pane_id":"p1"}}}'
        if "agent read" in joined:
            return 0, COMPOSER["claude"]
        return 0, "{}"


class ForbiddenGh:
    def __call__(self, argv):
        raise AssertionError(f"coordinator 不得讀 issue／PR 內容：{argv}")


def forge(kind, url=URL):
    return {"kind": kind, "handoff_url": url, "pr": None, "pr_state": None}


def looked():
    return {"keywords": ["範圍"], "sources": {"references": 3, "issues": 5}, "hits": []}


def esc():
    return {"kind": "needs_decision", "issue": 7, "question": "是否放寬範圍？",
            "options": [{"name": "A", "impact": "多改兩個檔"}, {"name": "B", "impact": "拆新 issue"}],
            "recommendation": "B", "url": URL}


class Dispatch(unittest.TestCase):
    def test_dispatch_opens_tab_and_lead(self):
        h = FakeHerdr()
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, h, cwd="<workdir>/demo_ws", box=box)
        flat = [" ".join(c) for c in h.calls]
        self.assertTrue(any("tab create" in c and "i7" in c for c in flat))
        self.assertTrue(any("agent start i7-claude-lead" in c for c in flat))

    def test_dispatch_with_machine(self):
        h = FakeHerdr()
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, h, cwd="<workdir>/demo_ws", machine="win", box=box)
        self.assertTrue(all(c[:2] == ["--machine", "win"] for c in h.calls))

    def test_watch_uses_agent_wait(self):
        h = FakeHerdr()
        coordinator.watch(7, h)
        self.assertEqual(h.calls[0][:3], ["agent", "wait", "i7-claude-lead"])


class Table(unittest.TestCase):
    def test_states_from_report(self):
        t = coordinator.StatusTable()
        t.dispatched(7, NOW)
        self.assertEqual(t.rows[7]["state"], "進行中")
        t.on_forge(7, forge("done"), NOW)
        self.assertEqual(t.rows[7]["state"], "完成")
        self.assertEqual(t.rows[7]["handoff_url"], URL)
        self.assertEqual(t.rows[7]["updated"], NOW)

    def test_blocked_and_decision_states(self):
        t = coordinator.StatusTable()
        t.blocked(8, NOW)
        t.on_forge(9, forge("needs-decision"), NOW)
        self.assertEqual(t.rows[8]["state"], "被擋")
        self.assertEqual(t.rows[9]["state"], "需要決定")

    def test_forge_without_conclusion_changes_nothing(self):
        t = coordinator.StatusTable()
        t.dispatched(7, NOW)
        for fs in (forge(None), forge("needs-triage"), None, {}):
            self.assertFalse(t.on_forge(7, fs, NOW))
        self.assertEqual(t.rows[7]["state"], "進行中")

    def test_agent_status_updates_without_report(self):
        t = coordinator.StatusTable()
        t.dispatched(7, NOW)
        t.on_agent_status(7, "blocked", NOW)
        self.assertEqual(t.rows[7]["state"], "被擋")
        t.on_agent_status(7, "working", NOW)
        self.assertEqual(t.rows[7]["state"], "進行中")

    def test_render_has_no_body(self):
        t = coordinator.StatusTable()
        t.on_forge(7, forge("done"), NOW)
        out = t.render()
        self.assertIn("#7", out)
        self.assertIn(URL, out)
        self.assertIn("完成", out)


class Notify(unittest.TestCase):
    def test_only_done_blocked_decision_notify(self):
        t = coordinator.StatusTable()
        t.dispatched(7, NOW)
        self.assertIsNone(t.pop_notification())
        t.on_forge(7, forge("done"), NOW)
        self.assertIn("#7", t.pop_notification())
        self.assertIsNone(t.pop_notification())

    def test_working_never_notifies(self):
        t = coordinator.StatusTable()
        t.on_agent_status(7, "working", NOW)
        self.assertIsNone(t.pop_notification())


class Relay(unittest.TestCase):
    def test_relay_to_user_is_short(self):
        msg = coordinator.relay_to_user(report.format_notify(esc()), question="是否放寬範圍？", decision_kind="scope_change",
                                        lookup=looked())
        self.assertIn("#7", msg)
        self.assertIn(URL, msg)
        self.assertNotIn("多改兩個檔", msg)

    def test_relay_bad_input(self):
        with self.assertRaises(ValueError):
            coordinator.relay_to_user("hello")

    def test_user_reply_forwarded_to_lead(self):
        h = FakeHerdr()
        coordinator.forward_reply(7, "選 B", h)
        self.assertEqual(h.calls[0][:3], ["agent", "read", "i7-claude-lead"])
        self.assertEqual(h.calls[1][:3], ["agent", "prompt", "i7-claude-lead"])
        self.assertIn("選 B", h.calls[1][3])


class NoRead(unittest.TestCase):
    def test_full_flow_never_touches_gh(self):
        gh = ForbiddenGh()
        h = FakeHerdr()
        t = coordinator.StatusTable()
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, h, cwd="<workdir>/demo_ws", box=box)
        coordinator.watch(7, h)
        t.dispatched(7, NOW)
        t.on_forge(7, forge("needs-decision"), NOW)
        coordinator.relay_to_user(report.format_notify(esc()), question="是否放寬範圍？", decision_kind="scope_change",
                                  lookup=looked())
        coordinator.forward_reply(7, "選 B", h)
        t.on_forge(7, forge("done"), NOW)
        self.assertIsNotNone(gh)
        src = open(coordinator.__file__, encoding="utf-8").read()
        for bad in ("gh issue view", "gh pr diff", "gh pr view", '"gh"', "'gh'"):
            self.assertNotIn(bad, src)


class PersistAndHeartbeatTest(unittest.TestCase):
    def test_save_and_load_roundtrip_keeps_rows_and_pending(self):
        import tempfile
        t = coordinator.StatusTable()
        t.dispatched(7, 1000)
        t.on_forge(7, forge("done", "https://example.invalid/o/r/issues/7#issuecomment-1"), 1100)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "status.json")
            t.save(path)
            u = coordinator.StatusTable.load(path)
        self.assertEqual(u.rows[7]["state"], "完成")
        self.assertEqual(u.rows[7]["handoff_url"], "https://example.invalid/o/r/issues/7#issuecomment-1")
        self.assertEqual(u.pop_notification(), t.pop_notification())

    def test_load_missing_file_gives_empty_table(self):
        self.assertEqual(coordinator.StatusTable.load("/nonexistent-dir/none.json").rows, {})

    def test_load_corrupt_file_gives_empty_table(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            open(path, "w").write("{broken")
            self.assertEqual(coordinator.StatusTable.load(path).rows, {})

    def test_save_is_atomic_no_tmp_left(self):
        import tempfile
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        with tempfile.TemporaryDirectory() as d:
            t.save(os.path.join(d, "s.json"))
            self.assertEqual(os.listdir(d), ["s.json"])

    def test_stale_marks_suspected_stuck_once_and_notifies(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1000)
        self.assertEqual(t.check_stale(1500, timeout_s=600), [])
        self.assertEqual(t.check_stale(1700, timeout_s=600), [7])
        self.assertEqual(t.rows[7]["state"], "疑似卡住")
        self.assertIn("#7 疑似卡住", t.pop_notification())
        self.assertEqual(t.check_stale(5000, timeout_s=600), [])

    def test_report_after_stale_recovers(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1000)
        t.check_stale(2000, timeout_s=600)
        t.pop_notification()
        t.on_forge(7, forge("done", "https://example.invalid/o/r/issues/7#issuecomment-1"), 2100)
        self.assertEqual(t.rows[7]["state"], "完成")

    def test_finished_issue_never_stale(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1000)
        t.on_forge(7, forge("done", "https://example.invalid/o/r/issues/7#issuecomment-1"), 1010)
        self.assertEqual(t.check_stale(99999, timeout_s=600), [])


class HeartbeatSemanticsTest(unittest.TestCase):
    def test_working_agent_counts_as_heartbeat(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1000)
        t.on_agent_status(7, "working", 1500)
        self.assertEqual(t.check_stale(1900, timeout_s=600), [])

    def test_idle_agent_does_not_refresh_heartbeat(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1000)
        t.on_agent_status(7, "idle", 1500)
        self.assertEqual(t.check_stale(1700, timeout_s=600), [7])


if __name__ == "__main__":
    unittest.main()
