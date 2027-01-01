import unittest
from pathlib import Path

from test_agent_start_wait import SlowStart
from test_state_before_submit import sent_result_path


class RepairStart(SlowStart):
    def herdr(self, *a, check=True):
        if a[:2] == ("agent", "prompt") and not self.prompts:
            self.prompts.append(a[3])
            return {"result": {"agent": {"agent_status": "working"}}}
        if a[:2] == ("agent", "wait") and len(self.prompts) == 1:
            Path(sent_result_path(self.prompts[0])).write_text("[]")
            return {"result": {"agent": {"agent_status": "done"}}}
        return super().herdr(*a, check=check)


class RepairStartTest(unittest.TestCase):
    def test_repair_stall_waits_without_another_fix(self):
        drive = RepairStart(["idle", "working"])
        code, data = drive.run_polling()
        self.assertEqual(code, 0, data)
        self.assertEqual(data["result"], {"agent": drive.name})
        self.assertEqual(len(drive.prompts), 2)
        self.assertIn("上一次結果不合格", drive.prompts[1])
        self.assertEqual(drive.keys, [])
        self.assertEqual(drive.state()["fixes"], 1)
