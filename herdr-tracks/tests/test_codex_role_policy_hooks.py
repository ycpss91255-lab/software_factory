import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import _paths
import herdr_drive
from test_codex_policy_fixture import deploy_dependencies


class RolePolicyHooksTest(unittest.TestCase):
    def test_policy_guard_beside_existing_hooks_enables_network(self):
        source = Path(__file__).resolve().parents[1] / "hooks"
        for case in ("same_group", "later_group"):
            with self.subTest(case=case):
                ws = _paths.tmpdir()
                deploy_dependencies(ws)
                hook_dir = Path(ws) / ".herdr-tracks" / "app" / "hooks"
                hook_dir.mkdir(parents=True)
                entries = []
                for script in ("gh_explicit_account.py", "policy_guard.py"):
                    shutil.copyfile(source / script, hook_dir / script)
                    entries.append({"type": "command", "command": f"python3 -I {hook_dir / script}",
                                    "timeout": 30})
                if case == "same_group":
                    groups = [{"matcher": "Bash", "hooks": entries}]
                else:
                    groups = [{"matcher": "Bash", "hooks": entries[:1]},
                              {"matcher": "Bash", "hooks": entries[1:]}]
                (Path(ws) / ".codex").mkdir()
                (Path(ws) / ".codex" / "hooks.json").write_text(
                    json.dumps({"hooks": {"PreToolUse": groups}}), encoding="utf-8")
                config = Path(ws) / "config.toml"
                config.write_text('[codex.approval]\nbuilder = "policy"\n', encoding="utf-8")
                with patch.dict(os.environ, HERDR_TRACKS_CONFIG=str(config)):
                    args = herdr_drive.start_args("codex", "sf-i7-builder", worker=True, ws=ws)
                overrides = [value.replace(" ", "") for flag, value in zip(args, args[1:]) if flag == "-c"]
                self.assertIn("sandbox_workspace_write.network_access=true", overrides)
