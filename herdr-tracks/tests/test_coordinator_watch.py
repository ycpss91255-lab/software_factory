import io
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

    def poll(self, now, *extra):
        argv = ["watch", "--all", "--stuck", "--once", "--state", self.state, "--ws", self.ws]
        argv.extend(extra)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                rc = coordinator.main(argv, run=self.herdr, now=now, git=FakeGit(), forge=lambda n: self.report)
            except SystemExit as exc:
                rc = exc.code
        self.assertEqual(rc, 0, err.getvalue())
        return out.getvalue().strip()

    def test_prompt_requires_blocked_when_status_available(self):
        for status in ("blocked", None, "working"):
            with self.subTest(status=status):
                running().save(self.state)
                name = "i7-codex-builder" if status == "blocked" else "i7-claude-lead"
                self.herdr = FakeHerdr({"i7-claude-lead": WORK, "i7-codex-builder": WORK})
                self.herdr.screens[name] = APPROVAL
                self.herdr.statuses[name] = status
                self.assertEqual(self.poll(100), "")
                self.assertEqual(self.poll(219), "")
                out = self.poll(221)
                if status == "working":
                    self.assertNotIn("核准提示", out)
                else:
                    self.assertIn("#7 疑似卡住（核准提示）", out)

    def test_blocked_without_prompt_screen_does_not_report_approval(self):
        self.herdr.statuses["i7-codex-builder"] = "blocked"
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(219), "")
        self.assertNotIn("核准提示", self.poll(221))

    def test_prompt_screen_still_reports_approval_for_idle_done_or_unknown(self):
        for status in ("idle", "done", "unknown"):
            with self.subTest(status=status):
                running().save(self.state)
                self.herdr = FakeHerdr({"i7-claude-lead": APPROVAL, "i7-codex-builder": WORK})
                self.herdr.statuses["i7-claude-lead"] = status
                self.assertEqual(self.poll(100), "")
                self.assertEqual(self.poll(219), "")
                self.assertIn("#7 疑似卡住（核准提示）", self.poll(221))

    def test_quoted_prompt_keeps_role_stall_limit(self):
        self.herdr.screens["i7-claude-lead"] = APPROVAL
        self.herdr.statuses["i7-claude-lead"] = "working"
        self.assertEqual(self.poll(100), "")
        out = self.poll(3700)
        self.assertIn("#7 疑似卡住", out)
        self.assertNotIn("核准提示", out)

    def test_quoted_prompt_lead_still_counts_toward_team_stall(self):
        self.herdr.screens["i7-claude-lead"] = APPROVAL
        self.herdr.statuses["i7-claude-lead"] = "working"
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(2300), "")
        out = self.poll(2600)
        self.assertIn("#7 疑似卡住", out)
        self.assertNotIn("核准提示", out)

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
