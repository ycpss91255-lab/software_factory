import io
import json
import os
from contextlib import redirect_stdout
from unittest.mock import patch

from test_role_switch import SwitchCase
import roles


class IdentityTest(SwitchCase):
    def refused(self, command, extra=()):
        before = self.current()
        out = io.StringIO()
        with patch.dict(os.environ, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ISSUE="7"), redirect_stdout(out):
            os.environ.pop("HERDR_TRACKS_ROLE", None)
            rc = roles.main([command, "--ws", self.ws, "--config", self.cfg_path, "--reason", "週額度不足",
                             "--quota", json.dumps(self.quota), *extra])
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.current(), before)
        self.assertIn("coordinator", out.getvalue())

    def test_lead_pane_without_role_cannot_switch_or_restore(self):
        with self.subTest("switch"):
            self.refused("switch", ["--changes", json.dumps(dict(coding="agy"))])
        rc, out = self.invoke(dict(coding="agy"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.current()["coding"], "agy")
        with self.subTest("restore"):
            self.refused("restore")
