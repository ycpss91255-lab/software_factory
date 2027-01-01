import json
import unittest
from pathlib import Path

from test_codex_turn_start import TurnFailDrive
from test_state_before_submit import STALLED, sent_result_path


class SlowStart(TurnFailDrive):
    def __init__(self, states):
        super().__init__("› ", reply=STALLED)
        self.states = iter(states)
        self.observed = []

    def status(self, name):
        if not self.prompts:
            return "idle"
        status = next(self.states, "working")
        self.observed.append(status)
        return status

    def herdr(self, *a, check=True):
        if a[:2] == ("agent", "wait"):
            if self.prompts:
                Path(sent_result_path(self.prompts[-1])).write_text(json.dumps({"agent": self.name}))
            return {"result": {"agent": {"agent_status": "done"}}}
        return super().herdr(*a, check=check)


class StartWaitTest(unittest.TestCase):
    def test_sent_task_waits_for_working_without_duplicate(self):
        for states in (["idle", "working"], ["working"]):
            with self.subTest(states=states):
                drive = SlowStart(states)
                code, data = drive.run_polling()
                self.assertEqual(code, 0, data)
                self.assertEqual(data["result"], {"agent": drive.name})
                self.assertIn("working", drive.observed)
                self.assertEqual(len(drive.prompts), 1)
                self.assertEqual(drive.keys, [])
                self.assertEqual(drive.state()["fixes"], 0)
