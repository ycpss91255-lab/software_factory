import json
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _paths
import test_approve_in_process as harness
from test_drive_login_screen import AGY_IDLE
from test_lead_auto_roles import AutoCase
from test_lead_quota_builder import RepeatedQuotaScreens
from test_lead_restart import ScriptedCase
from test_quota_drive import CODEX_IDLE, QuotaDrive, sent_result_path
from test_state_before_submit import STALLED

NOTICE = """⚠ You've reached your Google AI Ultra quota limit. Resets Jan 5 at 8:46 AM.
You are subscribed to the best Google AI plan.
Add AI credits:
"""
RULE = "─" * 98
SCREEN = NOTICE + f"\n{RULE}\n>\n{RULE}\n" + """Antigravity CLI  quota limit reached
Quota limit reached  (Google AI Ultra)

> Add AI credits
  Purchase top-up credits in your browser
  Switch model
  Continue with another available model (/model)
  Not now
  Wait until quota resets Jan 5 at 8:46 AM

Keyboard: ↑/↓ navigate  enter select  esc close
"""
EMPTY_IDLE = f"\n{RULE}\n>\n{RULE}\nGemini Neon (High) | Ctx 0% | Usage: 7d 100% ↻ 5d\n<workdir>\n"
USAGE = "\nGemini Neon (High) | Ctx 4% | Usage: 7d 100% ↻ 3d\n"
STATUS = USAGE + "~/s/w/1/gh-global-flags | ⎇ fix/1240-gh-global-flags | (+0,-0)\n"
START = datetime(2027, 1, 1).timestamp()
RESET = datetime(2027, 1, 5, 8, 46).timestamp()


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(time.time(), tz)


class AgyQuotaTest(unittest.TestCase):
    def check_reset(self, run, expected_sent):
        with patch("herdr_drive.datetime", Clock), patch("time.time", return_value=START):
            code, result = run.run()
        self.assertEqual(run.sent, expected_sent)
        self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "quota"), result)
        self.assertEqual(result["reset_at"], RESET)

    def test_menu_with_status_blocks_before_dispatch(self):
        for footer in (USAGE, STATUS):
            with self.subTest(footer=footer):
                self.check_reset(QuotaDrive("agy", SCREEN + footer), [])

    def test_notice_with_at_reports_dated_reset(self):
        self.check_reset(QuotaDrive("agy", NOTICE), [])

    def test_only_active_menu_blocks_dispatch(self):
        def finish(message):
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        for history in ("Explain quota limits\n", NOTICE, SCREEN):
            with self.subTest(history=history):
                run = QuotaDrive("agy", history + AGY_IDLE)
                run.on_prompt = finish
                code, result = run.run()
                self.assertEqual((code, result["status"]), (0, "ok"), result)
                self.assertEqual(run.sent, ["prompt"])
        self.check_reset(QuotaDrive("agy", SCREEN), [])

    def test_past_quota_above_empty_input_allows_dispatch(self):
        def finish(message):
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        for history in (NOTICE, SCREEN):
            with self.subTest(history=history):
                run = QuotaDrive("agy", history + EMPTY_IDLE)
                run.on_prompt = finish
                code, result = run.run()
                self.assertEqual((code, result["status"]), (0, "ok"), result)
                self.assertEqual(run.sent, ["prompt"])

    def test_past_menu_with_status_above_input_allows_dispatch(self):
        def finish(message):
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        for kind, idle in (("agy", AGY_IDLE), ("agy", EMPTY_IDLE), ("codex", CODEX_IDLE)):
            with self.subTest(kind=kind, idle=idle):
                run = QuotaDrive(kind, SCREEN + STATUS + "\n" + idle)
                run.on_prompt = finish
                code, result = run.run()
                self.assertEqual((code, result["status"]), (0, "ok"), result)
                self.assertEqual(run.sent, ["prompt"])

    def test_menu_after_prompt_reports_quota_without_keys(self):
        run = QuotaDrive("agy", AGY_IDLE)

        def show_menu(message):
            run.screen = SCREEN
            return STALLED

        run.on_prompt = show_menu
        self.check_reset(run, ["prompt"])


class AgyDispatchTest(ScriptedCase):
    def test_recorded_menu_reset_prevents_early_agy_dispatch(self):
        self.screen = RepeatedQuotaScreens()
        self.screen.agent.screen = SCREEN
        tmp = _paths.tmpdir()
        config = harness.BASE_CFG.replace('coding="codex"', 'coding="agy"')
        with patch.object(harness, "BASE_CFG", config), patch("herdr_drive.datetime", Clock), \
                patch("time.time", lambda: START + self.screen.waited):
            rc, result = self.cli(tmp)
            records = list(Path(tmp).rglob("quota-agy.json"))
            self.assertEqual(len(records), 1, result)
            record = json.loads(records[0].read_text())
            self.assertEqual((record["kind"], record["reset_at"]), ("agy", RESET))
            self.assertIn(rc, (2, 3), result)
            self.screen.issue_labels.clear()
            self.screen.waited += 60
            rc, result = self.cli(tmp)
            self.assertIn(rc, (2, 3), result)
            self.assertEqual([a[0] for a in self.screen.attempts], [0])
            self.assertEqual(self.screen.agent.sent, [])
            self.assertEqual(self.screen.keys, [])


class AgySwitchTest(AutoCase):
    def test_status_after_prompt_switches_builder_and_reports_quota(self):
        agent = QuotaDrive("agy", AGY_IDLE)
        answer = self.answer

        def show_menu(message):
            agent.screen = SCREEN + STATUS
            return STALLED

        def dispatch(argv):
            if self.calls == [("builder", "agy")]:
                self.update(95)
                code, data = agent.run()
                return code, json.dumps(data)
            return answer(argv)

        agent.on_prompt = show_menu
        self.answer = dispatch
        with patch("herdr_drive.datetime", Clock), patch("time.time", return_value=START):
            rc, result = self.cli(self.tmp)
        record = Path(self.tmp, "box", "quota-agy.json")
        self.assertTrue(record.exists(), result)
        data = json.loads(record.read_text())
        self.assertEqual((data["kind"], data["reset_at"]), ("agy", RESET))
        self.assertEqual(agent.sent, ["prompt"])
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["agy", "codex"])
        self.assertEqual((rc, result["status"]), (0, "done"), result)
        reports = [body for body in self.screen.comments if "coding：agy → codex" in body]
        self.assertTrue(reports, self.screen.comments)
        self.assertRegex(reports[0], r"原因：\S+")
        self.assertIn("codex 95%", reports[0])
