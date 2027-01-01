import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
from idle_screens import COMPOSER  # noqa: E402


class PollTest(unittest.TestCase):
    def run_main(self, extra, wait_result, status="working"):
        d = _paths.tmpdir()
        task, schema = os.path.join(d, "t.md"), os.path.join(d, "s.json")
        open(task, "w").write("x")
        json.dump({"type": "object"}, open(schema, "w"))
        argv = ["x", "--name", "n", "--task-file", task, "--schema-file", schema,
                "--use-pane", "p", "--box", os.path.join(d, "box"), *extra]

        def fake_herdr(*a, **k):
            if a[:2] == ("agent", "read"):
                return {"raw": COMPOSER["claude"]}
            return wait_result if a[:2] == ("agent", "wait") else {}

        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(hd, "ensure_agent"), \
                mock.patch.object(hd, "screen", return_value=""), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd, "agent_status", return_value=status), \
                mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            hd.main()
        return cm.exception.code, out.getvalue()

    def test_poll_timeout_returns_running_exit_5(self):
        code, out = self.run_main(["--poll-s", "1"], {"error": "timeout waiting for agent"})
        self.assertEqual(code, 5)
        self.assertEqual(json.loads(out)["status"], "running")

    def test_blocked_still_exit_3(self):
        wait = {"result": {"agent": {"agent_status": "blocked"}}}
        code, out = self.run_main(["--poll-s", "1"], wait, status="blocked")
        self.assertEqual(code, 3)

    def test_poll_default_is_480(self):
        ap_src = open(hd.__file__, encoding="utf-8").read()
        self.assertIn('"--poll-s", type=int, default=480', ap_src)


if __name__ == "__main__":
    unittest.main()
