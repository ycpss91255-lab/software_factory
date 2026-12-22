import os
import unittest

from test_collapsed_command_prompt import GH_H10
from test_state_before_submit import PILOT_STATE_HASH, STALLED, SentDrive


class ClaudeDrive(SentDrive):
    def __init__(self):
        super().__init__(STALLED)
        self.draft = ""
        self.activity = "idle"
        self.retry_starts = False
        self.banner = ""
        self.other_draft = False
        self.approval_on_stall = False

    def status(self, name):
        return self.activity

    def screen(self, name, lines=80):
        rule = "─" * 72
        return f"{self.banner}\n{rule}\n❯ {self.draft}\n{rule}\nCtx 0%"

    def herdr(self, *a, check=True):
        result = super().herdr(*a, check=check)
        if a[:2] == ("agent", "prompt"):
            if self.reply:
                self.draft = "另一項工作" if self.other_draft else a[3]
                if self.approval_on_stall:
                    self.banner = GH_H10
            else:
                self.activity = "working"
        elif a[1:2] == ("send-keys",):
            if self.other_draft or self.activity == "working" or self.banner:
                self.banner = "意外送出按鍵"
                self.activity = "blocked"
                return result
            if "ctrl+u" in a[3:]:
                self.draft = ""
            if "enter" in a[3:] and self.draft == self.prompts[0] and (
                    self.retry_starts or self.keys.count("enter") > 1):
                self.activity = "working"
                self.draft = ""
        return result


class DelayedDrive(ClaudeDrive):
    observed_idle = False

    def status(self, name):
        if self.keys.count("enter") == 1 and self.draft == self.prompts[0]:
            if not self.observed_idle:
                self.observed_idle = True
                return "idle"
            self.activity = "working"
            self.draft = ""
        return super().status(name)


class UnsentTaskTest(unittest.TestCase):
    def test_retry_current_draft_when_agent_reports_done(self):
        d = ClaudeDrive()
        d.activity = "done"
        d.retry_starts = True
        code, data = d.run("claude")
        self.assertEqual((code, data["status"], data.get("agent_status")),
                         (5, "running", "working"))
        self.assertEqual(d.state()["hash"], d.new)

    def test_retry_waits_for_delayed_start(self):
        d = DelayedDrive()
        code, data = d.run("claude")
        self.assertEqual((code, data["status"], data.get("agent_status")),
                         (5, "running", "working"))
        self.assertEqual(d.state()["hash"], d.new)

    def test_approval_appearing_on_stall_remains_pending(self):
        d = ClaudeDrive()
        d.approval_on_stall = True
        code, data = d.run("claude")
        self.assertEqual((code, data["status"], data.get("reason")),
                         (3, "blocked", "approval_prompt"))
        self.assertIn("Would you like to run", data["screen"])

    def test_retry_starts_only_idle_agent_with_current_draft(self):
        for activity, other in (("idle", True), ("working", False), ("idle", False)):
            with self.subTest(activity=activity, other=other):
                d = ClaudeDrive()
                d.retry_starts = True
                d.activity = activity
                d.other_draft = other
                code, data = d.run("claude")
                self.assertEqual(d.state()["hash"], d.new)
                self.assertNotIn("意外送出按鍵", str(data))
                if other:
                    self.assertEqual(code, 4)
                    self.assertIn("另一項工作", data["screen"])
                elif activity == "working" and code == 4:
                    self.assertEqual(data["error"], "交派後 agent 沒有開始動作")
                else:
                    self.assertEqual((code, data["status"], data.get("agent_status")),
                                     (5, "running", "working"))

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
