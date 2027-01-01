import os
import textwrap
import unittest
from unittest import mock

from test_codex_idle_screen import IDLE, STATUS
from test_state_before_submit import PILOT_STATE_HASH
from test_draft_retry_limit import EmptyPaneDrive


def codex_task(text):
    return "› " + "\n  ".join(textwrap.wrap(text, 60)) + "\n"


class CodexWrappedDrive(EmptyPaneDrive):
    def screen(self, name, lines=80):
        if self.draft:
            return "• DONE\n\n" + codex_task(self.draft) + STATUS
        return IDLE + STATUS


class CodexWrappedDraftTest(unittest.TestCase):
    def test_wrapped_draft_above_status_retries_to_limit_then_restores_state(self):
        for limit in (1, 2):
            with self.subTest(limit=limit), mock.patch.dict(os.environ, HERDR_PROMPT_RETRIES=str(limit)):
                drive = CodexWrappedDrive()
                drive.prior(PILOT_STATE_HASH)
                before = drive.state()
                code, data = drive.run("codex")
                self.assertEqual((code, data["status"]), (4, "failed"), data)
                self.assertEqual(drive.keys, ["enter"] * limit, data["error"])
                self.assertEqual(len(drive.prompts), 1)
                self.assertIn(drive.name, data["error"])
                self.assertRegex(data["error"], rf"(?<!\d){limit}\s*次")
                self.assertRegex(data["error"], r"(?<![\d.])[1-9]\d*(?:\.\d+)?\s*秒")
                self.assertEqual(drive.state(), before)
