import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import _paths
import herdr_drive
from test_codex_policy_fixture import deploy_dependencies


class RolePolicyTest(unittest.TestCase):
    def test_network_requires_matching_policy_dependencies(self):
        for relative in ("shared/policy.py", "policy.default.toml"):
            for case in ("missing", "changed"):
                with self.subTest(relative=relative, case=case):
                    ws = _paths.tmpdir()
                    self.register_hook(ws)
                    dependency = Path(ws) / ".herdr-tracks" / "app" / relative
                    if case == "missing":
                        dependency.unlink()
                    else:
                        dependency.write_bytes(dependency.read_bytes() + b"\n")
                    config = Path(ws) / "config.toml"
                    config.write_text('[codex.approval]\nbuilder = "policy"\n', encoding="utf-8")
                    args = herdr_drive.start_args("codex", "sf-i7-builder", worker=True, ws=ws, config=config)
                    self.assertNotIn("sandbox_workspace_write.network_access=true", "".join(args).replace(" ", ""))

    def register_hook(self, ws, script="policy_guard.py", matcher="Bash"):
        deploy_dependencies(ws)
        target = Path(ws) / ".herdr-tracks" / "app" / "hooks" / script
        target.parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[1] / "hooks" / script, target)
        command = {"type": "command", "command": f"python3 -I {target}", "timeout": 30}
        group = {"matcher": matcher, "hooks": [command]}
        hooks = Path(ws) / ".codex" / "hooks.json"
        hooks.parent.mkdir()
        hooks.write_text(json.dumps({"hooks": {"PreToolUse": [group]}}), encoding="utf-8")
        return hooks, target

    def test_policy_keeps_approval_without_confirmed_bash_guard(self):
        for case in ("absent", "missing_script", "unreadable", "invalid", "other_hook", "wrong_tool"):
            with self.subTest(case=case):
                ws = _paths.tmpdir()
                config = Path(ws) / "config.toml"
                config.write_text('[codex.approval]\nbuilder = "policy"\n', encoding="utf-8")
                if case == "other_hook":
                    self.register_hook(ws, "gh_explicit_account.py")
                elif case == "wrong_tool":
                    self.register_hook(ws, matcher="Edit")
                elif case != "absent":
                    hooks, target = self.register_hook(ws)
                    if case == "missing_script":
                        target.unlink()
                    elif case == "unreadable":
                        hooks.unlink()
                        hooks.mkdir()
                    elif case == "invalid":
                        hooks.write_text(hooks.read_text(encoding="utf-8")[:-1], encoding="utf-8")
                with patch.dict(os.environ, HERDR_TRACKS_CONFIG=str(config)):
                    args = herdr_drive.start_args("codex", "i7-codex-builder", worker=True, ws=ws)
                self.assertEqual(args[args.index("-s") + 1], "workspace-write")
                self.assertEqual(args[args.index("-a") + 1], "on-request")
                self.assertNotIn("sandbox_workspace_write.network_access=true", "".join(args).replace(" ", ""))

    def test_policy_mode_enables_network_only_for_selected_role(self):
        ws = _paths.tmpdir()
        self.register_hook(ws)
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
