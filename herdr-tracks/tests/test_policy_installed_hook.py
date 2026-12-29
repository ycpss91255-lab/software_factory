from pathlib import Path
import unittest

import _paths
import herdr_drive
from init_helpers import install_harness


class InstalledHookTest(unittest.TestCase):
    def test_installed_workspace_enables_policy_mode_for_selected_roles(self):
        ws = Path(_paths.tmpdir()).resolve()
        install_harness(str(ws))
        config = ws / "config.toml"
        config.write_text('[codex.approval]\nbuilder="policy"\ntest_writer="policy"\nreviewer="policy"\n')
        for role in ("builder", "test-writer", "review-spec"):
            with self.subTest(role=role):
                args = herdr_drive.start_args("codex", f"sf-i7-{role}", worker=True, ws=str(ws), config=str(config))
                self.assertIn("sandbox_workspace_write.network_access=true", args)
