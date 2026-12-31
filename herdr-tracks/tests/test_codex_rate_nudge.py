import os
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd
from test_codex_update_menu import REMOTE, ROLES, configs, started_args


class CodexRateNudgeTest(unittest.TestCase):
    def test_each_worker_disables_model_nudge_only_for_its_process(self):
        home = Path(_paths.tmpdir())
        config = home / "config.toml"
        original = "[notice]\nhide_rate_limit_model_nudge = false\n"
        config.write_text(original)
        with mock.patch.dict(os.environ, CODEX_HOME=str(home)):
            for extra in ((), REMOTE):
                for role, name in (*ROLES, ("review", "i7-codex-review-standards-r1")):
                    with self.subTest(name=name, remote=bool(extra)):
                        flags = configs(started_args(role, name, extra=extra))
                        self.assertEqual(config.read_text(), original)
                        self.assertIn("notice.hide_rate_limit_model_nudge=true", flags)
