import json
import unittest
from pathlib import Path

import test_coordinator_watch as watch


class FreshWatch(unittest.TestCase):
    poll = watch.WatchTest.poll

    def setUp(self):
        watch.WatchTest.setUp(self)
        config = Path(self.ws, "demo.toml")
        config.write_text('[coordinator]\nsummary_limit = 512\n', encoding="utf-8")
        self.herdr.screens["i7-claude-lead"] = "private-old-conversation"
        table = watch.running()
        table.rows[7]["config"] = str(config)
        table.save(self.state)
        self.url = "https://github.com/o/r/issues/7#issuecomment-42"
        self.report = dict(kind="needs-coordinator", handoff_url=self.url,
                           reason="重跑 '單元測試' $(echo x)\n第二行")

    def starts(self):
        return [call for call in self.herdr.calls if "decider" in " ".join(call)
                and call[:2] not in (["agent", "list"], ["pane", "read"])]

    def test_fresh_once_for_literal_report(self):
        notices = [self.poll(100), self.poll(501)]
        self.assertEqual(len(self.starts()), 1)
        command = self.starts()[0]
        self.assertNotIn("--resume", command)
        self.assertNotIn("--continue", command)
        self.assertNotIn("private-old-conversation", " ".join(command))
        self.assertTrue(any(self.report["reason"] in arg for arg in command))
        self.assertEqual(notices, ["", ""])

    def test_oversized_summary_uses_location(self):
        self.report["reason"] = "大" * 4096
        notice = self.poll(100)
        self.assertEqual(len(self.starts()), 1)
        command = self.starts()[0]
        summary = next((arg for arg in command if self.url in arg), "")
        self.assertIn(self.url, summary)
        self.assertLessEqual(len(summary), 512)
        self.assertNotIn("大", "".join(command))
        self.assertEqual(notice, "")

    def test_aborted_decider_escalates_once(self):
        runner = self.herdr

        def abort(argv):
            result = runner(argv)
            return (1, "decider exited") if "decider" in " ".join(argv) else result

        self.herdr = abort
        first = self.poll(100)
        self.assertTrue(any("decider" in " ".join(call) for call in runner.calls))
        self.assertIn(self.url, first)
        self.assertEqual(self.poll(101), "")

    def test_paused_then_queued_team_stays_silent(self):
        queue = Path(self.ws, "state.queue.json")
        for entry in (dict(status="running", pause=dict(reason="等待", basis="#7")),
                      dict(status="queued")):
            queue.write_text(json.dumps({"issues": {"7": entry}, "options": {}}))
            self.assertEqual(self.poll(200), "")
            self.assertEqual(self.starts(), [])


class DecisionAuthority(unittest.TestCase):
    def test_coordinator_cannot_approve_owner_actions(self):
        import io
        from contextlib import redirect_stdout
        import coordinator
        from test_coordinator_decide import FakeIO

        for action in ("花錢購買服務", "對外發布產品", "刪除他人資料", "改變產品方向", "重跑測試"):
            with self.subTest(action=action):
                basis = " " if action == "重跑測試" else "依 AGENTS.md:8"
                args = ["decide", "--config", "demo.toml", "--issue", "7",
                        "--by", "coordinator", "--kind", "approve", "--basis", basis, action]
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = coordinator.main(args, decide_io=FakeIO())
                result = json.loads(out.getvalue())
                self.assertNotEqual(rc, 0, result)
                self.assertIn("error", result)
                self.assertNotIn("decided", result)
                if basis.strip():
                    self.assertIn("coordinator", out.getvalue())


class DeciderUsage(unittest.TestCase):
    def test_decider_sessions_count_once(self):
        import test_usage

        fixture = test_usage.UsageTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.claude("first", role="decider")
        fixture.claude("second", role="decider", size=20)
        fixture.claude("build", role="builder")
        report = fixture.report("--issue", "39")
        self.assertIn("decider", report["roles"])
        self.assertEqual(report["roles"]["decider"]["calls"], 2)
        self.assertEqual(report["roles"]["decider"]["tokens"], 58)
        self.assertEqual(report["total"]["tokens"], 82)
