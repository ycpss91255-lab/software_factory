import unittest

from test_codex_idle_screen import IDLE, STATUS
from test_codex_wrapped_draft import CodexWrappedDrive, codex_task
import herdr_drive as hd


class SentHistoryDrive(CodexWrappedDrive):
    def __init__(self):
        super().__init__()
        self.idle_checks = 0

    def sent(self):
        return "enter" in self.keys

    def screen(self, name, lines=80):
        if self.sent():
            return codex_task(self.prompts[0]) + "\n" + IDLE + STATUS
        return super().screen(name, lines)

    def status(self, name):
        if self.sent() and self.activity == "idle":
            self.idle_checks += 1
            if self.idle_checks > hd.RETRY_POLLS + 2:
                self.activity = "working"
        return super().status(name)


class CodexSentHistoryTest(unittest.TestCase):
    def test_task_moved_to_history_waits_without_another_enter(self):
        drive = SentHistoryDrive()
        code, data = drive.run("codex")
        self.assertEqual(drive.keys, ["enter"], data)
        self.assertEqual(len(drive.prompts), 1)
        self.assertEqual((code, data["status"], data.get("agent_status")), (5, "running", "working"), data)
        self.assertEqual(drive.state()["hash"], drive.new)
        self.assertEqual(drive.state()["phase"], "submitted")
