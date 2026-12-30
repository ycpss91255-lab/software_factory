import os
import textwrap
import unittest

from test_no_prompt_suggestion import box_screen
from test_state_before_submit import STALLED, SentDrive


class TruncatedDrive(SentDrive):
    def __init__(self, stuck=False):
        super().__init__(STALLED)
        self.stuck = stuck
        self.draft = ""
        self.executed = []
        self.phases = []

    def status(self, name):
        return "working" if self.executed else "idle"

    def screen(self, name, lines=80):
        rule = "─" * 72
        return f"{rule}\n> {self.draft}\n{rule}\nCtx 0%"

    def phase(self):
        return self.state().get("phase") if os.path.exists(self.state_path) else None

    def herdr(self, *a, check=True):
        if a[:2] == ("agent", "prompt"):
            self.phases.append(self.phase())
            if not self.prompts:
                self.draft = a[3][8:]
            else:
                self.executed.append(self.draft + a[3])
                self.draft = ""
                self.reply = None
        elif a[1:2] == ("send-keys",):
            for key in a[3:]:
                if key == "enter" and self.draft:
                    self.executed.append(self.draft)
                    self.draft = ""
                elif key in ("ctrl+u", "ctrl+U", "esc") and not self.stuck:
                    self.draft = ""
        return super().herdr(*a, check=check)


class WrappedTruncatedDrive(TruncatedDrive):
    marker = "❯"

    def screen(self, name, lines=80):
        return box_screen(*textwrap.wrap(self.draft, 28)).replace("❯", self.marker)


class TruncatedTaskTest(unittest.TestCase):
    def test_wrapped_truncated_draft_is_resent_once_for_each_kind(self):
        for kind, marker in (("agy", ">"), ("claude", "❯")):
            with self.subTest(kind=kind):
                drive = WrappedTruncatedDrive()
                drive.marker = marker
                code, data = drive.run(kind)
                self.assertEqual(drive.executed, [drive.prompts[0]])
                self.assertEqual((code, data["status"]), (5, "running"))

    def test_resend_executes_complete_task_once(self):
        drive = TruncatedDrive()
        code, data = drive.run("agy")
        self.assertEqual(drive.executed, [drive.prompts[0]])
        self.assertEqual((code, data["status"]), (5, "running"))
        self.assertEqual(drive.phase(), "submitted")

    def test_unsent_task_never_marked_submitted(self):
        drive = TruncatedDrive(stuck=True)
        drive.run("agy")
        self.assertTrue(drive.prompts)
        self.assertFalse(drive.executed)
        self.assertNotIn("submitted", [*drive.phases, drive.phase()])

    def test_failed_clear_stops_without_mixing_tasks(self):
        drive = TruncatedDrive(stuck=True)
        code, data = drive.run("agy")
        self.assertTrue(drive.keys)
        self.assertNotIn("enter", drive.keys)
        self.assertEqual(len(drive.prompts), 1)
        self.assertEqual(drive.executed, [])
        self.assertIn((code, data["status"]), [(3, "blocked"), (4, "failed")])

    def test_rerun_with_uncleared_draft_stops_without_sending(self):
        drive = TruncatedDrive(stuck=True)
        drive.run("agy")
        code, data = drive.run("agy")
        self.assertIn((code, data["status"]), [(3, "blocked"), (4, "failed")])
        self.assertEqual(len(drive.prompts), 1)
        self.assertEqual(drive.executed, [])
        self.assertNotEqual(drive.phase(), "submitted")

    def test_rerun_after_failed_clear_executes_complete_task_once(self):
        drive = TruncatedDrive(stuck=True)
        drive.run("agy")
        self.assertEqual(drive.executed, [])
        drive.stuck = False
        code, data = drive.run("agy")
        self.assertEqual(drive.executed, [drive.prompts[0]])
        self.assertEqual((code, data["status"]), (5, "running"))
        self.assertEqual(drive.phase(), "submitted")
