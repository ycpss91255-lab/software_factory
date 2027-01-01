import io
import json
import os
from contextlib import redirect_stdout
from unittest.mock import patch

from test_role_switch import SwitchCase
import roles


class CoordinatorTest(SwitchCase):
    def call(self, command, *extra):
        out = io.StringIO()
        with patch.dict(os.environ), redirect_stdout(out):
            for name in ("HERDR_TRACKS_AGENT", "HERDR_TRACKS_ISSUE", "HERDR_TRACKS_ROLE"):
                os.environ.pop(name, None)
            rc = roles.main([command, "--ws", self.ws, "--config", self.cfg_path, "--reason", "週額度不足",
                             "--quota", json.dumps(self.quota), *extra])
        self.assertEqual(rc, 0, out.getvalue())

    def test_session_without_team_markers_can_switch_and_restore(self):
        self.quota["codex"] = 45
        before = self.current()
        self.call("switch", "--changes", json.dumps(dict(coding="agy")))
        self.assertEqual(self.current(), dict(before, coding="agy"))
        self.call("restore")
        self.assertEqual(self.current(), before)
