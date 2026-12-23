import json
import unittest

import _paths
import lead_run
from test_lead_run import make
from test_tester_approvals import RUN_SCREEN


class PolicyOutputTest(unittest.TestCase):
    def test_lead_receives_command_reason_and_options(self):
        command = "sudo ls"
        screen = RUN_SCREEN.format(cmd=command)

        def herdr(args):
            if args[:2] == ["agent", "list"]:
                call = drive.calls[-1]
                agent = {"name": call[call.index("--name") + 1], "pane_id": "p1"}
                return 0, json.dumps({"result": {"agents": [agent]}})
            if args[:2] == ["pane", "read"]:
                return 0, screen
            return 0, "{}"

        runner, drive, _ = make(_paths.tmpdir(), herdr_run=herdr)
        drive.on("builder", (3, {"status": "blocked", "screen": screen}))
        with self.assertRaises(lead_run.Waiting) as waiting:
            runner.verify(7)
        detail = waiting.exception.detail
        self.assertIn(command, detail)
        self.assertRegex(detail, "系統權限|提權|提升權限|管理員")
        self.assertRegex(detail, "拒絕|擋下|退回")
        self.assertRegex(detail, "上報|核准|批准")
        self.assertNotIn("Press enter to confirm", detail)
