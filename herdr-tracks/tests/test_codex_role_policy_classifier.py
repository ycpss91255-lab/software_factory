import json
from pathlib import Path
import shutil
import unittest

import _paths
import herdr_drive
from test_codex_policy_fixture import deploy_dependencies


class RolePolicyClassifierTest(unittest.TestCase):
    def test_network_requires_matching_uncovered_classifier(self):
        source = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"
        for case in ("missing", "changed"):
            with self.subTest(case=case):
                ws = _paths.tmpdir()
                deploy_dependencies(ws)
                app = Path(ws) / ".herdr-tracks" / "app"
                target = app / "hooks" / "policy_guard.py"
                target.parent.mkdir()
                shutil.copyfile(source, target)
                entry = {"type": "command", "command": f"python3 -I {target}", "timeout": 30}
                hooks = Path(ws) / ".codex" / "hooks.json"
                hooks.parent.mkdir()
                hooks.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [entry]}]}}),
                                 encoding="utf-8")
                classifier = app / "shared" / "uncovered.py"
                if case == "missing":
                    classifier.unlink()
                else:
                    classifier.write_bytes(classifier.read_bytes() + b"\n")
                config = Path(ws) / "config.toml"
                config.write_text('[codex.approval]\nbuilder = "policy"\n', encoding="utf-8")
                args = herdr_drive.start_args("codex", "sf-i7-builder", worker=True, ws=ws, config=config)
                overrides = [value.replace(" ", "") for flag, value in zip(args, args[1:]) if flag == "-c"]
                self.assertNotIn("sandbox_workspace_write.network_access=true", overrides)
