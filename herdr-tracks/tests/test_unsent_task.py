import os
import unittest

from test_state_before_submit import PILOT_STATE_HASH, STALLED, SentDrive


class ClaudeDrive(SentDrive):
    def __init__(self):
        super().__init__(STALLED)
        self.draft = ""
        self.activity = "idle"
        self.retry_starts = False
        self.banner = ""

    def status(self, name):
        return self.activity

    def screen(self, name, lines=80):
        rule = "─" * 72
        return f"{self.banner}\n{rule}\n❯ {self.draft}\n{rule}\nCtx 0%"

    def herdr(self, *a, check=True):
        result = super().herdr(*a, check=check)
        if a[:2] == ("agent", "prompt"):
            if self.reply:
                self.draft = a[3]
            else:
                self.activity = "working"
        elif a[1:2] == ("send-keys",):
            if "ctrl+u" in a[3:]:
                self.draft = ""
            if "enter" in a[3:] and self.draft == self.prompts[0] and (
                    self.retry_starts or self.keys.count("enter") > 1):
                self.activity = "working"
                self.draft = ""
        return result


class UnsentTaskTest(unittest.TestCase):
    def test_still_unsent_restores_state_and_rerun_dispatches(self):
        for prior in (None, PILOT_STATE_HASH):
            with self.subTest(prior=prior):
                d = ClaudeDrive()
                if prior:
                    d.prior(prior)
                before = d.state() if prior else None
                code, data = d.run("claude")
                self.assertEqual((code, data["status"]), (4, "failed"))
                after = d.state() if os.path.exists(d.state_path) else None
                d.reply = None
                code, data = d.run("claude")
                self.assertEqual((after, code, data.get("agent_status")), (before, 5, "working"))
                self.assertEqual(d.state()["hash"], d.new)
