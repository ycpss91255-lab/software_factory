import json
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _paths
import test_approve_in_process as harness
from test_drive_login_screen import AGY_IDLE
from test_lead_quota_builder import RepeatedQuotaScreens
from test_lead_restart import ScriptedCase
from test_quota_drive import QuotaDrive, sent_result_path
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
