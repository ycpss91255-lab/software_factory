import json
import os
import subprocess
from unittest.mock import patch

from test_lead_role_audit import LogCase


class SourceCase(LogCase):
    def setUp(self):
        super().setUp()
        self.snapshot = self.root / "weekly-quota.json"
        self.stats = json.loads(self.snapshot.read_text())
        self.snapshot.unlink()
        env = patch.dict(os.environ, HERDR_TRACKS_WEEKLY_QUOTA_COMMAND="fixture-weekly-quota")
        env.start()
        self.addCleanup(env.stop)
        run = self.screen.run

        def query(argv, **kw):
            if argv[0] == "fixture-weekly-quota":
                return subprocess.CompletedProcess(argv, 0, json.dumps(self.stats), "")
            return run(argv, **kw)

        self.screen.run = query


class SourceTest(SourceCase):
    def test_fetch_before_launch(self):
        self.stats["agy"]["approval"] = False
        self.stats["codex"]["remaining"] = 98
        self.stats["codex"]["logged_in"] = False
        rc, result = self.cli(self.tmp)
        self.assertEqual(self.calls, [], result)
        self.assertIn(rc, (2, 3))
        self.assertTrue(self.snapshot.is_file())
        self.assertEqual(json.loads(self.snapshot.read_text()), self.stats)
        self.stats["agy"]["approval"] = True
        self.completed(self.tmp)
        self.assertEqual(self.calls[0], ("builder", "agy"))
        self.assertEqual(self.rows("coding")[0]["quota"], dict(codex=98, agy=70, claude=80))

    def test_unreadable_vendor_does_not_hide_other_quotas(self):
        del self.stats["codex"]
        self.completed(self.tmp)
        self.assertEqual(self.calls[0], ("builder", "codex"))
        row = self.rows("coding")[0]
        self.assertEqual(row["quota"], dict(codex=None, agy=70, claude=80))
        self.assertTrue(row["reason"])
