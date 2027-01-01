import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: E402
from init_helpers import CHAIN_TOML, WsCase, complete_marker, fake_gh_env, snapshot, trust_codex_hooks  # noqa: E402

TOOL = os.path.join(os.path.dirname(__file__), "..", "use", "use_check.py")


class CliTest(WsCase):
    def test_codex_writer_requires_current_trust_for_each_hook(self):
        complete_marker(self.ws, home=self.home)
        roles = ('[roles]\ncoding="agy"\nreview="claude"\nsupervise="claude"\n'
                 'triage="claude"\nresearch="agy"\nacceptance="claude"\n'
                 'code_review="agy"\nfinal_review="claude"\n')
        cfg, env = self.chain_config(roles + 'test_writers=["claude", "codex"]\n')
        env["HOME"] = self.home
        hooks = Path(self.ws, ".codex", "hooks.json")
        groups = json.loads(hooks.read_text())["hooks"]["PreToolUse"]
        commands = [(g, i, hook) for g, group in enumerate(groups)
                    for i, hook in enumerate(group["hooks"])]
        self.assertTrue(any("/policy_guard.py" in hook["command"] for _, _, hook in commands))
        state = Path(self.home, ".codex", "config.toml")
        folders = state.read_text().split("[hooks.state.")[0]

        def record(g, index, hook):
            identity = dict(event_name="pre_tool_use", matcher=groups[g]["matcher"],
                            hooks=[{"async": False, **hook}])
            raw = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            digest = hashlib.sha256(raw.encode()).hexdigest()
            return f'[hooks.state."{hooks}:pre_tool_use:{g}:{index}"]\ntrusted_hash = "sha256:{digest}"\n'

        def check():
            rc, out, _ = self.run_cli("--ws", self.ws, "--config", cfg, env=env)
            return rc, json.loads(out)

        records = [record(*command) for command in commands]
        for pos, (g, i, hook) in enumerate(commands):
            partial = folders + "".join(records[:pos] + records[pos + 1:])
            stale = record(g, i, dict(hook, timeout=hook["timeout"] + 1))
            for case, extra in (("missing", ""), ("changed", stale)):
                with self.subTest(group=g, index=i, case=case):
                    state.write_text(partial + extra)
                    rc, result = check()
                    self.assertEqual(rc, 6, result)
                    message = " ".join(result["problems"] + [result["hint"]])
                    self.assertIn(f"cd {self.ws} && codex --no-daemon -c 'project_root_markers=[\".herdr-tracks\"]'", message)
                    self.assertIn("Trust all", message)

        state.write_text(folders + "".join(records))
        rc, result = check()
        self.assertEqual(rc, 0, result)
        self.assertTrue(result["ok"])
        self.assertNotIn("Trust all", " ".join(result["warnings"]))

        state.write_text(folders + records[0])
        Path(cfg).write_text(roles + 'test_writers=["claude"]\n' + CHAIN_TOML)
        rc, result = check()
        self.assertEqual(rc, 0, result)
        self.assertIn("Trust all", " ".join(result["warnings"]))

    NO_CODEX = {"coding": "agy", "supervise": "claude", "review": "claude", "triage": "claude", "research": "agy",
                "test_writers": ["claude"], "acceptance": "claude", "code_review": "agy", "final_review": "claude"}

    def check_roles(self, roles):
        body = "[roles]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in roles.items())
        cfg, env = self.chain_config(body)
        rc, out, _ = self.run_cli("--ws", self.ws, "--config", cfg, env=env)
        return rc, json.loads(out)

    def forget_codex_hooks(self):
        state = Path(self.home, ".codex", "config.toml")
        state.write_text(state.read_text().split("[hooks.state.")[0])

    def assert_blocked_with_trust_command(self, rc, result):
        self.assertEqual(rc, 6, result)
        message = " ".join(result["problems"] + [result["hint"]])
        self.assertIn(f"cd {self.ws} && codex --no-daemon", message)
        self.assertIn("Trust all", message)

    def test_codex_in_any_role_requires_hook_trust(self):
        complete_marker(self.ws, home=self.home)
        self.forget_codex_hooks()
        rc, result = self.check_roles(self.NO_CODEX)
        self.assertEqual(rc, 0, result)
        for role in ("coding", "review", "triage", "research", "acceptance", "code_review", "final_review"):
            with self.subTest(role=role):
                self.assert_blocked_with_trust_command(*self.check_roles({**self.NO_CODEX, role: "codex"}))
        with self.subTest(role="recorded by init"):
            settings = Path(self.ws, ".herdr-tracks", "settings")
            settings.mkdir(exist_ok=True)
            Path(settings, "role_code_review.json").write_text('{"key": "role_code_review", "value": "codex"}')
            roles = {k: v for k, v in self.NO_CODEX.items() if k != "code_review"}
            self.assert_blocked_with_trust_command(*self.check_roles(roles))

    def test_codex_hook_added_after_trust_blocks_until_it_is_trusted(self):
        complete_marker(self.ws, home=self.home)
        roles = {**self.NO_CODEX, "coding": "codex"}
        rc, result = self.check_roles(roles)
        self.assertEqual(rc, 0, result)
        hooks = Path(self.ws, ".codex", "hooks.json")
        data = json.loads(hooks.read_text())
        existing = data["hooks"]["PreToolUse"][0]["hooks"]
        existing.append({**existing[0], "timeout": existing[0]["timeout"] + 1})
        hooks.write_text(json.dumps(data))
        self.assert_blocked_with_trust_command(*self.check_roles(roles))
        trust_codex_hooks(self.home, self.ws)
        rc, result = self.check_roles(roles)
        self.assertEqual(rc, 0, result)

    def run_cli(self, *args, env=None, cwd=None):
        p = subprocess.run([sys.executable, "-I", os.path.abspath(TOOL), *args],
                           capture_output=True, text=True, env=env, cwd=cwd)
        return p.returncode, p.stdout, p.stderr

    def chain_config(self, extra=""):
        d = _paths.tmpdir()
        cfg = os.path.join(d, "chain.toml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(extra + CHAIN_TOML)
        return cfg, fake_gh_env(d)

    def test_complete_marker_exits_0(self):
        complete_marker(self.ws)
        cfg, env = self.chain_config()
        before = snapshot(self.tmp)
        rc, out, _ = self.run_cli("--ws", self.ws, "--config", cfg, env=env)
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["ok"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_ws_dir_pointing_to_another_workspace_blocks_with_correction_hint(self):
        other = os.path.join(self.tmp, "pilot_ws")
        complete_marker(self.ws)
        complete_marker(other)
        cfg, env = self.chain_config(f"[workspace]\nws_dir = {json.dumps(other)}\n")
        env["HOME"] = self.home
        rc, out, _ = self.run_cli("--ws", self.ws, "--config", cfg, env=env)
        result = json.loads(out)
        self.assertEqual(rc, 6, out)
        self.assertFalse(result.get("ok", False))
        message = " ".join(result["problems"] + [result["hint"]])
        self.assertIn(self.ws, message)
        self.assertIn(other, message)
        self.assertIn("ws_dir", message)
        self.assertRegex(result["hint"], r"(?i)fix|correct|update|edit|change|set|修正|修改")

    def test_ws_dir_mismatch_hint_points_to_the_config_file_not_to_init(self):
        other = os.path.join(self.tmp, "pilot_ws")
        complete_marker(self.ws)
        complete_marker(other)
        cfg, env = self.chain_config(f"[workspace]\nws_dir = {json.dumps(other)}\n")
        env["HOME"] = self.home
        rc, out, _ = self.run_cli("--ws", self.ws, "--config", cfg, env=env)
        result = json.loads(out)
        self.assertIn(cfg, result["hint"])
        self.assertNotIn("init.py", result["hint"])
        self.assertNotIn("init_launch.py", result["hint"])
        self.assertEqual(rc, 6, out)

    def test_equivalent_workspace_paths_pass_on_either_side(self):
        workspace = os.path.join(self.home, "base_ws")
        complete_marker(workspace)
        link = os.path.join(self.home, "alias_ws")
        os.symlink(workspace, link, target_is_directory=True)
        for alias in (workspace + "/", "~/base_ws", link):
            for ws, ws_dir in ((workspace, alias), (alias, workspace)):
                with self.subTest(ws=ws, ws_dir=ws_dir):
                    cfg, env = self.chain_config(f"[workspace]\nws_dir = {json.dumps(ws_dir)}\n")
                    env["HOME"] = self.home
                    rc, out, _ = self.run_cli("--ws", ws, "--config", cfg, env=env)
                    self.assertEqual(rc, 0, out)
                    self.assertTrue(json.loads(out)["ok"])

    def test_workspace_installed_and_checked_via_symlink_has_no_harness_drift(self):
        link = os.path.join(self.home, "alias_ws")
        os.symlink(self.ws, link, target_is_directory=True)
        complete_marker(link)
        cfg, env = self.chain_config(
            f'[workspace]\nws_dir = {json.dumps(self.ws)}\n[init]\noutdated = "block"\n'
        )
        env["HOME"] = self.home
        rc, out, err = self.run_cli("--ws", link, "--config", cfg, env=env)
        self.assertEqual(rc, 0, out)
        result = json.loads(out)
        self.assertTrue(result["ok"])
        self.assertFalse(result["outdated"])
        self.assertNotIn("harness differs", " ".join(result["problems"] + result["warnings"] + [err]))

    def test_symlinked_ws_passes_blocking_drift_check_however_it_was_installed(self):
        for installed_by in ("real_path", "symlink"):
            with self.subTest(installed_by=installed_by):
                workspace = os.path.join(self.tmp, installed_by, "demo_ws")
                os.makedirs(workspace)
                link = os.path.join(self.home, f"{installed_by}_ws")
                os.symlink(workspace, link, target_is_directory=True)
                complete_marker(link if installed_by == "symlink" else workspace)
                cfg, env = self.chain_config(
                    f'[workspace]\nws_dir = {json.dumps(workspace)}\n[init]\noutdated = "block"\n'
                )
                env["HOME"] = self.home
                rc, out, _ = self.run_cli("--ws", link, "--config", cfg, env=env)
                self.assertEqual(rc, 0, out)
                self.assertFalse(json.loads(out)["outdated"])

    def test_ws_dir_alias_cannot_hide_a_different_workspace_with_the_same_name(self):
        other = os.path.join(self.tmp, "pilot", "demo_ws")
        complete_marker(self.ws)
        complete_marker(other)
        os.symlink(other, os.path.join(self.home, "demo_ws"), target_is_directory=True)
        cfg, env = self.chain_config('[workspace]\nws_dir = "~/demo_ws/"\n')
        env["HOME"] = self.home
        rc, out, _ = self.run_cli("--ws", other, "--config", cfg, env=env)
        self.assertEqual(rc, 0, out)
        self.assertTrue(json.loads(out)["ok"])

        rc, out, _ = self.run_cli("--ws", self.ws, "--config", cfg, env=env)
        self.assertEqual(rc, 6, out)
        result = json.loads(out)
        self.assertFalse(result.get("ok", False))
        self.assertIn("ws_dir", " ".join(result["problems"] + [result["hint"]]))

    def test_empty_ws_does_not_fall_back_to_complete_current_workspace(self):
        complete_marker(self.ws)
        cfg, env = self.chain_config(f"[workspace]\nws_dir = {json.dumps(self.ws)}\n")
        env["HOME"] = self.home
        rc, out, _ = self.run_cli("--ws", "", "--config", cfg, env=env, cwd=self.ws)
        self.assertEqual(rc, 6, out)
        self.assertIn("ws does not exist", " ".join(json.loads(out)["problems"]))

    def test_absent_marker_exits_6_with_example(self):
        before = snapshot(self.tmp)
        rc, out, _ = self.run_cli("--ws", self.ws)
        self.assertEqual(rc, 6)
        res = json.loads(out)
        self.assertEqual(res["status"], "init-incomplete")
        self.assertIn("interactive mode", res["hint"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_outdated_warns_on_stderr_and_config_can_block(self):
        complete_marker(self.ws, skill_version="0.0.1")
        cfg, env = self.chain_config()
        rc, out, err = self.run_cli("--ws", self.ws, "--config", cfg, env=env)
        self.assertEqual(rc, 0)
        self.assertIn("rerun init", err)
        json.loads(out)
        cfg, env = self.chain_config('[init]\noutdated = "block"\n')
        rc, _, _ = self.run_cli("--ws", self.ws, "--config", cfg, env=env)
        self.assertEqual(rc, 6)

    def test_bad_config_exits_1(self):
        cfg = os.path.join(self.tmp, "bad.toml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write('[init]\noutdated = "maybe"\n')
        rc, out, _ = self.run_cli("--ws", self.ws, "--config", cfg)
        self.assertEqual(rc, 1)
        self.assertIn("error", json.loads(out))
        rc, _, _ = self.run_cli("--ws", self.ws, "--config", os.path.join(self.tmp, "none.toml"))
        self.assertEqual(rc, 1)

    def test_no_skip_flags(self):
        for flag in ("--skip-init-check", "--force", "--no-check"):
            rc, _, _ = self.run_cli("--ws", self.ws, flag)
            self.assertEqual(rc, 2, flag)


if __name__ == "__main__":
    unittest.main()
