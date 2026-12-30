import json
from pathlib import Path

from init_helpers import WsCase, init, snapshot


class StatusLineTest(WsCase):
    def setUp(self):
        super().setUp()
        self.personal = Path(self.home, ".claude", "settings.json")
        self.local = Path(self.ws, ".claude", "settings.json")
        self.personal.parent.mkdir()
        self.command = {"type": "command", "command": "sh 'my status.sh'"}
        self.personal.write_text(json.dumps({
            "statusLine": dict(self.command, refreshInterval=37)
        }, indent=4) + "\n")

    def plan(self):
        return init.run(self.ws, home=self.home)

    def status(self):
        rows = [r for r in self.plan()["items"]
                if "statusline" in r["name"].lower().replace("-", "").replace("_", "")]
        self.assertEqual(len(rows), 1, "缺少唯一的 statusLine 計畫項目")
        return rows[0]

    def test_preview_interval_and_destination(self):
        before = snapshot(self.tmp)
        row = self.status()
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(row["state"], "missing")
        self.assertRegex(row["detail"], r"\b37(?!\d)")
        self.assertIn(".claude/settings.json", row["detail"].replace("\\", "/"))
