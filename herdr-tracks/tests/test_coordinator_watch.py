import io
import json
from pathlib import Path
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout

import _paths  # noqa: F401
import coordinator
import team_layout
from test_ws_code_names import configure_code
from test_coordinator_stuck import APPROVAL, WORK, FakeGit, FakeHerdr, running


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.state = os.path.join(self.ws, "state.json")
        running().save(self.state)
        self.herdr = FakeHerdr({"i7-claude-lead": WORK, "i7-codex-builder": WORK})
        self.report = None

    def writer(self, suffix, screen):
        configure_code(self.ws, "sf")
        name = "sf-i7-test-writer" + suffix
        self.herdr = FakeHerdr({"sf-i7-lead": WORK, name: screen})
        table = team_layout.new_table(7, "t7", None, None, False, 0.5)
        table["slots"].update({"lead": "p-sf-i7-lead", "tester#2": "p-" + name})
        team_layout.save_table(os.path.join(self.ws, ".box"), 7, table)

    def poll(self, now, *extra, forge=None):
        argv = ["watch", "--all", "--stuck", "--once", "--state", self.state, "--ws", self.ws]
        argv.extend(extra)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                rc = coordinator.main(argv, run=self.herdr, now=now, git=FakeGit(),
                                      forge=forge or (lambda n: self.report))
            except SystemExit as exc:
                rc = exc.code
        self.assertEqual(rc, 0, err.getvalue())
        return out.getvalue().strip()

    def test_done_with_handoff_once_across_watch_restarts(self):
        url = "https://example.invalid/o/r/issues/7#issuecomment-10"
        self.assertEqual(self.poll(100), "")
        self.report = {"kind": "done", "handoff_url": url}
        self.assertEqual(self.poll(101).splitlines().count(f"#7 完成 {url}"), 1)
        self.assertEqual(self.poll(102), "")
        self.assertEqual(self.poll(401), "")

    def test_idle_notice_once_when_last_dispatch_finishes(self):
        table = running()
        table.dispatched(8, 0)
        table.save(self.state)
        self.herdr.screens["i8-claude-lead"] = WORK
        reports = {7: {"kind": "done"}}
        notice = "目前沒有進行中的派工"
        self.assertNotIn(notice, self.poll(100, forge=reports.get))
        reports[8] = {"kind": "done"}
        self.assertEqual(self.poll(101, forge=reports.get).splitlines().count(notice), 1)
        self.assertEqual(self.poll(102, forge=reports.get), "")

    def test_writer_approval_after_two_minutes(self):
        self.writer("", APPROVAL)
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(219), "")
        self.herdr.screens["sf-i7-lead"] += "step two\n"
        self.assertIn("#7 疑似卡住（核准提示）", self.poll(221))

    def test_later_round_writer_approval_after_two_minutes(self):
        for suffix in ("-r2", "-r3"):
            with self.subTest(suffix=suffix):
                running().save(self.state)
                self.writer(suffix, APPROVAL)
                self.assertEqual(self.poll(100), "")
                self.assertEqual(self.poll(219), "")
                self.herdr.screens["sf-i7-lead"] += "step two\n"
                self.assertIn("#7 疑似卡住（核准提示）", self.poll(221))

    def test_writer_tester_override(self):
        args = ("--stuck-after", "lead=60", "--stuck-after", "tester=420")
        for suffix in ("", "-r2", "-r3"):
            with self.subTest(suffix=suffix):
                running().save(self.state)
                self.writer(suffix, WORK)
                self.assertEqual(self.poll(100, *args), "")
                self.assertEqual(self.poll(519, *args), "")
                self.assertIn("#7 疑似卡住", self.poll(521, *args))

    def test_approval_despite_lead_progress(self):
        self.herdr.screens["i7-codex-builder"] = APPROVAL
        self.poll(100)
        self.herdr.screens["i7-claude-lead"] += "step two\n"
        self.assertIn("#7 疑似卡住（核准提示）", self.poll(3700))

    def test_quiet_until_team_stalls_then_repeat_while_unresolved(self):
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(101), "")
        self.assertIn("#7 疑似卡住", self.poll(3700))
        self.assertEqual(self.poll(3701), "")
        self.assertIn("#7 疑似卡住", self.poll(7300))
        self.herdr.screens["i7-codex-builder"] += "tests passed\n"
        self.assertEqual(self.poll(7301), "")

    def test_lead_escalation_includes_handoff_link(self):
        url = "https://example.invalid/o/r/issues/7#issuecomment-9"
        self.assertEqual(self.poll(100), "")
        self.report = {"kind": "needs-coordinator", "handoff_url": url}
        alert = self.poll(101)
        self.assertIn("#7 需 coordinator 決定", alert)
        self.assertIn(url, alert)
        self.assertEqual(self.poll(102), "")
        self.assertIn(url, self.poll(3701))

    def quota_wait(self, until):
        path = Path(self.ws, ".box", "lead-7.state.json")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"quota_until": until}))

    def test_lead_waiting_for_quota_does_not_stall(self):
        self.quota_wait(5000)
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(3700), "")
        self.assertEqual(json.loads(Path(self.state).read_text())["rows"]["7"]["state"], "等待額度")

    def test_stale_quota_deadline_starts_idle_clock_at_expiry(self):
        del self.herdr.screens["i7-codex-builder"]
        self.quota_wait(300)
        args = ("--stuck-after", "lead=60")
        self.assertEqual(self.poll(100, *args), "")
        self.assertEqual(self.poll(335, *args), "")
        self.assertIn("#7 疑似卡住", self.poll(361, *args))

    def test_builder_approval_during_lead_quota_wait(self):
        self.quota_wait(5000)
        self.herdr.screens["i7-claude-lead"] += "lead 等待 GitHub 額度恢復，預計重試時間 5000\n"
        self.herdr.screens["i7-codex-builder"] = APPROVAL
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(219), "")
        self.assertIn("#7 疑似卡住（核准提示）", self.poll(221))

    def test_quota_text_on_screen_without_deadline_still_stalls(self):
        self.herdr.screens["i7-claude-lead"] += "lead 等待 GitHub 額度恢復，預計重試時間 5000\n"
        self.assertEqual(self.poll(100), "")
        self.assertIn("#7 疑似卡住", self.poll(3700))
