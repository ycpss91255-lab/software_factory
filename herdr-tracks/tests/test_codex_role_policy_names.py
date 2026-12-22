import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import _paths
import herdr_drive
from test_codex_policy_fixture import deploy_dependencies


class RolePolicyNamesTest(unittest.TestCase):
    def test_dispatched_names_follow_role_policy(self):
        ws = _paths.tmpdir()
        deploy_dependencies(ws)
        target = Path(ws) / ".herdr-tracks" / "app" / "hooks" / "policy_guard.py"
        target.parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py", target)
        group = {"matcher": "Bash", "hooks": [{"type": "command", "command": f"python3 -I {target}", "timeout": 30}]}
        (Path(ws) / ".codex").mkdir()
        (Path(ws) / ".codex" / "hooks.json").write_text(
            json.dumps({"hooks": {"PreToolUse": [group]}}), encoding="utf-8")
        config = Path(ws) / "config.toml"
        names = {
            "builder": ("sf-i7-builder", "i7-codex-builder"),
            "tester": ("sf-i7-tester", "sf-i7-tester-r2", "i7-codex-tester"),
            "test_writer": ("sf-i7-test-writer", "sf-i7-test-writer-r4", "i7-codex-test-writer-r2"),
            "reviewer": ("sf-i7-review-spec", "sf-i7-review-standards-r2", "sf-i7-review-final",
                         "i7-codex-review-spec"),
        }
        network = "sandbox_workspace_write.network_access=true"
        with patch.dict(os.environ, HERDR_TRACKS_CONFIG=str(config)):
            for selected in names:
                config.write_text("[codex.approval]\n" + "".join(
                    f'{role} = "{"policy" if role == selected else "on-request"}"\n' for role in names),
                    encoding="utf-8")
                for role, agents in names.items():
                    for name in agents:
                        with self.subTest(selected=selected, name=name):
                            args = herdr_drive.start_args("codex", name, worker=True, ws=ws)
                            overrides = [value.replace(" ", "") for flag, value in zip(args, args[1:])
                                         if flag == "-c"]
                            self.assertEqual(network in overrides, role == selected)
