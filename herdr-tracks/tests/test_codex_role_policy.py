import os
from pathlib import Path
import unittest
from unittest.mock import patch

import _paths
import herdr_drive


class RolePolicyTest(unittest.TestCase):
    def test_policy_mode_enables_network_only_for_selected_role(self):
        ws = _paths.tmpdir()
        config = Path(ws) / "config.toml"
        roles = {"builder": "builder", "tester": "tester", "test_writer": "test-writer",
                 "reviewer": "reviewer-spec"}
        network = "sandbox_workspace_write.network_access=true"
        with patch.dict(os.environ, HERDR_TRACKS_CONFIG=str(config)):
            for selected in roles:
                modes = {role: "policy" if role == selected else "on-request" for role in roles}
                config.write_text("[codex.approval]\n" + "".join(
                    f'{role} = "{mode}"\n' for role, mode in modes.items()), encoding="utf-8")
                for role, suffix in roles.items():
                    with self.subTest(selected=selected, role=role):
                        args = herdr_drive.start_args("codex", f"i7-codex-{suffix}", worker=True, ws=ws)
                        self.assertEqual(args[args.index("-s") + 1], "workspace-write")
                        self.assertEqual(args[args.index("-a") + 1], "on-request")
                        overrides = [value.replace(" ", "") for flag, value in zip(args, args[1:])
                                     if flag == "-c"]
                        self.assertEqual(network in overrides, role == selected)
