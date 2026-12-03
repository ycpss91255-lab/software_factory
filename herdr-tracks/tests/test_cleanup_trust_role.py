"""清理時移除信任記錄的步驟以 lead 角色執行（#180）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from test_cleanup import mkplan  # noqa: E402


class CleanupRoleTest(unittest.TestCase):
    def test_cleanup_trust_step_runs_as_lead_with_ws(self):
        p = mkplan(trust_script="<tools>/trust.py", branch="feat/7-demo", ws="<ws>")
        cmd = [i for i in p["items"] if i["kind"] == "trust"][0]["command"]
        self.assertEqual(cmd[cmd.index("--role") + 1], "lead")
        self.assertEqual(cmd[cmd.index("--ws") + 1], "<ws>")


if __name__ == "__main__":
    unittest.main()
