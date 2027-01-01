import json
import os
from pathlib import Path
import pty
import re
import shlex
import shutil
import subprocess
import sys
import threading
from unittest.mock import patch

from init_helpers import WsCase, complete_marker, snapshot, trust_codex_hooks


class DelegatedUpgrade(WsCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.ws)
        self.source = Path(self.tmp) / "source"
        self.app = self.source / "herdr-tracks"
        for part in ("herdr-tracks", "skills", "worktree-tools"):
            shutil.copytree(Path(__file__).resolve().parents[2] / part, self.source / part,
                            ignore=shutil.ignore_patterns("__pycache__", "tests", ".git"))
        self.config = self.root / "sf.toml"
        self.config.write_text('[workspace]\ndefault_branch = "agent"\n')
        (self.source / ".gitignore").write_text("__pycache__/\n")
        self.git("init", "-b", "agent")
        self.release("1.0.0")
        complete_marker(self.ws, skill_version="1.0.0", drop=("ws-harness",))
        self.cli("--only", "ws-harness", "--apply", "--yes", agent=False)
        trust_codex_hooks(self.home, self.ws)
        self.release("1.1.0")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.source, capture_output=True, check=True,
                       env=dict(os.environ, GIT_AUTHOR_NAME="fixture", GIT_COMMITTER_NAME="fixture",
                                GIT_AUTHOR_EMAIL="fixture@example.invalid",
                                GIT_COMMITTER_EMAIL="fixture@example.invalid"))

    def release(self, version):
        (self.app / "VERSION").write_text(version + "\n")
        self.git("add", ".")
        self.git("commit", "-m", version)

    def run_terminal(self, cmd, env, answers):
        master, slave = pty.openpty()
        chunks = []

        def drain():
            while True:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    return
                if not chunk:
                    return
                chunks.append(chunk)

        try:
            os.write(master, answers.encode())
            with subprocess.Popen(cmd, cwd=self.source, env=env, stdin=slave,
                                  stdout=slave, stderr=slave) as process:
                os.close(slave)
                reader = threading.Thread(target=drain, daemon=True)
                reader.start()
                try:
                    process.wait(timeout=15)
                    stuck = False
                except subprocess.TimeoutExpired:
                    process.kill()
                    stuck = True
            reader.join(timeout=5)
        finally:
            os.close(master)
        output = b"".join(chunks).decode(errors="replace")
        self.assertFalse(stuck, output)
        return process, output

    def cli(self, *args, agent=None, terminal=False, success=True, command=None, answers="yes\n"):
        cmd = command or [sys.executable, "-I", self.app / "init/init.py", "--ws", self.ws,
                          "--config", self.config, "--home", self.home, *args]
        env = dict(os.environ, CODEX_HOME=str(Path(self.home) / ".codex"))
        if agent is None and "--delegated-upgrade" in args:
            env.pop("HERDR_TRACKS_AGENT", None)
        else:
            env["HERDR_TRACKS_AGENT"] = "0" if agent is False else "1"
        if terminal:
            result, output = self.run_terminal(cmd, env, answers)
        else:
            result = subprocess.run(cmd, cwd=self.source, env=env, input="yes\n",
                                    capture_output=True, text=True, timeout=15)
            output = result.stdout + result.stderr
        if success is not None:
            self.assertEqual(result.returncode == 0, success, output)
        self.assertNotIn("unrecognized arguments", output)
        self.assertNotIn("Traceback", output)
        return output

    def state(self):
        return {path: digest for path, digest in snapshot(self.tmp).items()
                if not {".git", "__pycache__"} & set(Path(path).parts)}

    def complete_settings(self, target="src"):
        import commit_lint

        subprocess.run(["git", "init", "-q", "src"], cwd=self.ws, check=True)
        settings = self.root / ".herdr-tracks/settings"
        values = {"target_dir": target, "herdr_space": "demo", "workspace_code": "demo"}
        for key, value in values.items():
            if value:
                (settings / f"{key}.json").write_text(json.dumps({"key": key, "value": value}))
        (settings / "commit_lint_since.json").write_text(
            json.dumps({"version": commit_lint.COMMIT_LINT_SINCE_VERSION, "shas": []}))

    def test_single_consent_installs_trusts_and_enables_next_upgrade(self):
        import tomllib
        from init_helpers import codex_hook_records

        self.complete_settings()
        hooks = self.root / ".codex/hooks.json"
        old = hooks.read_bytes()
        module = self.app / "shared/ws_harness.py"
        module.write_text(module.read_text().replace("HOOK_TIMEOUT_S = 30", "HOOK_TIMEOUT_S = 31"))
        self.release("1.2.0")
        self.cli("--apply", "--grant-upgrade", agent=False, terminal=True)
        version = self.root / ".herdr-tracks/app/VERSION"
        self.assertEqual(version.read_text(), "1.2.0\n")
        self.assertNotEqual(old, hooks.read_bytes())
        home = Path(self.home)
        cfg = tomllib.loads((home / ".codex/config.toml").read_text())
        self.assertEqual(cfg["projects"][self.ws]["trust_level"], "trusted")
        for key, digest in codex_hook_records(self.ws).items():
            self.assertEqual(cfg["hooks"]["state"][key]["trusted_hash"], digest)
        claude = json.loads((home / ".claude.json").read_text())
        agy = json.loads((home / ".gemini/antigravity-cli/settings.json").read_text())
        for folder in (self.ws, str(self.root / "src")):
            self.assertTrue(claude["projects"][folder]["hasTrustDialogAccepted"])
            self.assertIn(folder, agy["trustedWorkspaces"])
        grant = json.loads((self.root / ".herdr-tracks/upgrade-delegation.json").read_text())
        self.assertEqual(grant["workspace"], self.ws)
        self.assertCountEqual(grant["allowed"], ["app", "skills", "hooks", "docs"])
        self.release("1.3.0")
        self.cli("--delegated-upgrade")
        self.assertEqual(version.read_text(), "1.3.0\n")


    def test_combined_upgrade_previews_before_consent_and_refuses_unsafe_input(self):
        self.complete_settings()
        before = self.state()
        for agent, terminal in ((True, True), (False, False)):
            self.cli("--apply", "--grant-upgrade", agent=agent, terminal=terminal, success=False)
            self.assertEqual(self.state(), before)
        self.cli("--apply", "--yes", "--grant-upgrade", agent=False, success=False)
        self.assertEqual(self.state(), before)
        output = self.cli("--apply", "--grant-upgrade", agent=False, terminal=True, success=False, answers="no\n")
        self.assertEqual(self.state(), before)
        for item in ("app/VERSION", self.ws, str(self.root / "src"), "hook", "--revoke-upgrade"):
            self.assertIn(item, output)
        self.assertRegex(output, r"(?i)trust|信任")
        self.assertRegex(output, r"(?i)delegat|委託")
        self.assertRegex(output, r"(?i)skills|技能")
        self.assertRegex(output, r"(?i)docs|文件")

    def test_combined_upgrade_accepts_the_agent_draft_with_one_yes(self):
        import guided
        import init

        self.complete_settings()
        with self.config.open("a") as stream:
            stream.write('[roles]\ncoding = "claude"\nfinal_review = "claude"\n')
        draft = "其他工具本週額度已用完"
        with patch.dict(os.environ, HERDR_TRACKS_CONFIG=str(self.config),
                        HERDR_TRACKS_SAME_VENDOR_REASON_DRAFT=draft):
            chain = next(item for item in init.items() if item.name == "role-chain")
            for question in chain.questions:
                path = self.root / f".herdr-tracks/settings/{question.key}.json"
                path.write_text(json.dumps({"key": question.key, "value": guided.default_for(question, self.ws)}))
            output = self.cli("--apply", "--grant-upgrade", agent=False, terminal=True, success=None,
                              answers="yes\n/skip\n")
        asked, prompt, result = output.partition("輸入 yes 確認")
        self.assertTrue(prompt, output)
        self.assertIn(draft, asked)
        self.assertRegex(asked, r"不同意|拒絕")
        self.assertNotRegex(asked, r"final_review≠coding|指紋|sha256")
        self.assertNotIn("輸入 yes 確認", result)
        self.assertRegex(result, r"(?:已確認|已寫入|已記錄|已儲存|已允許|完成).*" + draft)
        self.assertNotRegex(result, r"失敗|未確認")


    def refuse_combined(self, step, problem):
        output = self.cli("--apply", "--grant-upgrade", terminal=True, agent=False, success=False)
        self.assertFalse((self.root / ".herdr-tracks/upgrade-delegation.json").exists())
        reports = [line for line in output.splitlines() if re.search(problem, line, re.I)]
        self.assertRegex("\n".join(reports), step, output)
        return output

    def block_install(self):
        added = self.app / "use/upgrade_fixture"
        added.mkdir()
        (added / "example.py").write_text("value = 1\n")
        self.release("1.2.0")
        (self.root / ".herdr-tracks/app/use/upgrade_fixture").write_text("existing file")

    def test_combined_upgrade_reports_install_failure_without_grant(self):
        self.complete_settings()
        self.block_install()
        self.refuse_combined(r"(?i)install|安裝", "失敗|fail")

    def test_combined_upgrade_stops_before_trust_when_install_fails(self):
        self.complete_settings()
        self.block_install()
        before = snapshot(self.home)
        self.refuse_combined(r"(?i)install|安裝", "失敗|fail")
        self.assertEqual(snapshot(self.home), before)

    def test_combined_upgrade_reports_completed_install_when_trust_fails(self):
        self.complete_settings()
        (Path(self.home) / ".gemini").write_text("existing file")
        output = self.refuse_combined(r"(?i)trust|信任", "失敗|fail")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")
        self.assertRegex(output, r"(?i)安裝[^\n]*完成|完成[^\n]*安裝|已安裝|installed|install[^\n]*(complete|done)")

    def test_combined_upgrade_reports_unreadable_trust_without_grant(self):
        self.complete_settings()
        (Path(self.home) / ".codex/config.toml").write_text("[invalid\n")
        self.refuse_combined(r"(?i)trust|信任", "失敗|無法|不可|停止|衝突|fail|cannot|unable|stop|conflict")


    def test_combined_upgrade_collects_target_before_one_consent(self):
        self.complete_settings(target=None)
        subprocess.run(["git", "init", "-q", "project"], cwd=self.ws, check=True)
        marker = self.root / ".herdr-tracks/init.json"
        data = json.loads(marker.read_text())
        data["items"]["target-repo"].update(state="missing", completed_at=None)
        marker.write_text(json.dumps(data))
        target = self.root / ".herdr-tracks/settings/target_dir.json"
        self.cli("--apply", "--grant-upgrade", agent=False, terminal=True, answers="project\nyes\n")
        self.assertEqual(json.loads(target.read_text())["value"], "project")
        claude = json.loads((Path(self.home) / ".claude.json").read_text())
        self.assertTrue(claude["projects"][str(self.root / "project")]["hasTrustDialogAccepted"])
        self.assertTrue((self.root / ".herdr-tracks/upgrade-delegation.json").is_file())


    def test_upgrade_uses_granted_config(self):
        self.config = self.config.rename(self.root / "base.toml")
        self.cli("--grant-upgrade", agent=False, terminal=True)
        self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def test_upgrade_without_config_uses_granted_branch(self):
        self.config = self.config.rename(self.root / "base.toml")
        self.cli("--grant-upgrade", agent=False, terminal=True)
        (self.root / "sf.toml").write_text('[workspace]\ndefault_branch = "main"\n')
        command = [sys.executable, "-I", self.app / "init/init.py", "--ws", self.ws,
                   "--home", self.home, "--delegated-upgrade"]
        self.cli("--delegated-upgrade", command=command)
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def test_upgrade_rejects_config_substitution_without_writes(self):
        self.config = self.config.rename(self.root / "base.toml")
        self.cli("--grant-upgrade", agent=False, terminal=True)
        self.git("checkout", "-b", "main")
        self.release("1.2.0")
        self.config = self.root / "sf.toml"
        self.config.write_text('[workspace]\ndefault_branch = "main"\n')
        before = self.state()
        output = self.cli("--delegated-upgrade", success=False)
        self.assertEqual(self.state(), before)
        self.assertIn("base.toml", output)

    def test_grant_rejects_external_config(self):
        self.config = self.config.rename(self.root.parent / "base.toml")
        self.cli("--grant-upgrade", agent=False, terminal=True, success=False)
        self.assertFalse((self.root / ".herdr-tracks/upgrade-delegation.json").exists())

    def test_grant_rejects_symlink_to_workspace_config(self):
        link = self.root / "base.toml"
        link.symlink_to(self.config)
        self.config = link
        self.cli("--grant-upgrade", agent=False, terminal=True, success=False)
        self.assertFalse((self.root / ".herdr-tracks/upgrade-delegation.json").exists())

    def test_missing_delegation_refuses_without_writes(self):
        before = self.state()
        output = self.cli("--delegated-upgrade", success=False)
        self.assertRegex(output, r"(?i)委託|delegation")
        self.assertEqual(self.state(), before)

    def test_only_terminal_user_controls_delegation(self):
        before = self.state()
        for agent, terminal in ((True, True), (True, False), (False, False)):
            self.cli("--grant-upgrade", agent=agent, terminal=terminal, success=False)
            self.assertEqual(self.state(), before)
        self.cli("--grant-upgrade", agent=False, terminal=True)
        record = self.root / ".herdr-tracks/upgrade-delegation.json"
        grant = json.loads(record.read_text())
        self.assertEqual(grant["workspace"], self.ws)
        self.assertRegex(grant["date"], r"^\d{4}-\d{2}-\d{2}")
        self.assertCountEqual(grant["allowed"], ["app", "skills", "hooks", "docs"])
        granted = self.state()
        for action in ("--grant-upgrade", "--revoke-upgrade"):
            self.cli(action, terminal=True, success=False)
            self.assertEqual(self.state(), granted)
        self.cli("--revoke-upgrade", agent=False, terminal=True)
        revoked = self.state()
        self.cli("--delegated-upgrade", success=False)
        self.assertEqual(self.state(), revoked)

    def grant(self, workspace=None, allowed=("app", "skills", "hooks", "docs")):
        record = self.root / ".herdr-tracks/upgrade-delegation.json"
        record.write_text(json.dumps({
            "workspace": workspace or self.ws, "date": "2026-01-01",
            "allowed": list(allowed),
        }))
        return record

    def without_config(self, action):
        return [sys.executable, "-I", self.app / "init/init.py", "--ws", self.ws, "--home", self.home, action]

    def test_grant_without_config_upgrades_with_sf_toml(self):
        self.cli(command=self.without_config("--grant-upgrade"), agent=False, terminal=True)
        self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def test_record_without_config_field_upgrades_without_config_option(self):
        self.grant()
        self.cli("--delegated-upgrade", command=self.without_config("--delegated-upgrade"))
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def config_via_parent_link(self):
        link = self.root.parent / "parent-link"
        link.symlink_to(self.root.parent, target_is_directory=True)
        return link / self.root.name / "sf.toml"

    def assert_grant_upgrades_with_canonical_config(self, config):
        self.config = config
        self.cli("--grant-upgrade", agent=False, terminal=True)
        self.config = self.root / "sf.toml"
        self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def test_grant_accepts_config_with_dotdot(self):
        self.assert_grant_upgrades_with_canonical_config(self.root / ".herdr-tracks" / ".." / "sf.toml")

    def test_grant_accepts_config_via_parent_link(self):
        self.assert_grant_upgrades_with_canonical_config(self.config_via_parent_link())

    def test_legacy_upgrade_accepts_config_with_dotdot(self):
        self.grant()
        self.config = self.root / ".herdr-tracks" / ".." / "sf.toml"
        self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def test_legacy_upgrade_accepts_config_via_parent_link(self):
        self.grant()
        self.config = self.config_via_parent_link()
        self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def test_legacy_upgrade_accepts_symlink_to_sf_toml(self):
        self.grant()
        link = self.root / "alias.toml"
        link.symlink_to(self.config)
        self.config = link
        self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def test_legacy_upgrade_treats_empty_config_as_omitted(self):
        self.grant()
        self.config = ""
        self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")

    def test_record_without_config_field_rejects_other_config(self):
        self.grant()
        self.config = self.root / "base.toml"
        self.config.write_text('[workspace]\ndefault_branch = "agent"\n')
        before = self.state()
        output = self.cli("--delegated-upgrade", success=False)
        self.assertIn("sf.toml", output)
        self.assertEqual(self.state(), before)

    def test_record_without_config_field_rejects_same_name_elsewhere(self):
        self.grant()
        self.config = self.root / "nested/sf.toml"
        self.config.parent.mkdir()
        self.config.write_text('[workspace]\ndefault_branch = "agent"\n')
        before = self.state()
        self.cli("--delegated-upgrade", success=False)
        self.assertEqual(self.state(), before)

    def test_grant_rejects_symlink_via_equivalent_paths(self):
        (self.root / "base.toml").symlink_to(self.config)
        parent_link = self.config_via_parent_link().with_name("base.toml")
        for config in (self.root / ".herdr-tracks" / ".." / "base.toml", parent_link):
            with self.subTest(config=config):
                self.config = config
                self.cli("--grant-upgrade", agent=False, terminal=True, success=False)
                self.assertFalse((self.root / ".herdr-tracks/upgrade-delegation.json").exists())

    def test_agent_cannot_upgrade_with_valid_delegation(self):
        self.grant()
        before = self.state()
        self.cli("--delegated-upgrade", agent=True, success=False)
        self.assertEqual(self.state(), before)

    def test_init_done_after_delegated_upgrade(self):
        path = self.root / ".herdr-tracks/init.json"
        marker = json.loads(path.read_text())
        marker["items"]["ws-harness"].setdefault("fingerprint", "a" * 64)
        path.write_text(json.dumps(marker))
        self.grant()
        self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")
        plan = json.loads(self.cli("--only", "ws-harness", "--json", agent=False))
        self.assertEqual([(r["name"], r["state"]) for r in plan["items"]], [("ws-harness", "done")])

    def test_upgrade_records_delegated_actor_and_changes(self):
        record = self.grant()
        grant = record.read_bytes()
        config = self.config.read_bytes()
        output = self.cli("--delegated-upgrade")
        self.assertEqual((self.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")
        self.assertEqual(record.read_bytes(), grant)
        self.assertEqual(self.config.read_bytes(), config)
        self.assertRegex(output, r"(?i)restore|還原")
        log = self.root / ".herdr-tracks/upgrades.jsonl"
        event = json.loads(log.read_text().splitlines()[-1])
        self.assertEqual(event["before"], "1.0.0")
        self.assertEqual(event["after"], "1.1.0")
        self.assertIn(".herdr-tracks/app/VERSION", event["files"])
        self.assertIn(event["actor"], ("agent", "coordinator"))
        self.assertEqual(event["mode"], "委託執行")
        self.assertFalse(event.get("user_consent"))

    def test_main_only_commit_is_outside_configured_branch(self):
        self.grant()
        self.git("checkout", "-b", "main")
        self.release("1.2.0")
        before = snapshot(self.ws)
        output = self.cli("--delegated-upgrade", success=False)
        self.assertIn("agent", output)
        self.assertRegex(output, r"(?i)branch|分支")
        self.assertEqual(snapshot(self.ws), before)

    def test_changed_hook_registration_requires_fresh_trust(self):
        self.grant()
        module = self.app / "shared/ws_harness.py"
        source = module.read_text()
        changed = source.replace("HOOK_TIMEOUT_S = 30", "HOOK_TIMEOUT_S = 31")
        self.assertNotEqual(source, changed)
        module.write_text(changed)
        self.release("1.2.0")
        before = self.state()
        output = self.cli("--delegated-upgrade", success=False)
        self.assertRegex(output, r"(?i)trust|信任")
        self.assertIn("hook", output.lower())
        self.assertEqual(self.state(), before)

    def test_out_of_scope_changes_are_listed_before_writes(self):
        self.grant()
        path = self.root / ".herdr-tracks/init.json"
        marker = json.loads(path.read_text())
        pending = ("role-chain", "sandbox-consent", "target-repo", "herdr-space", "trust")
        for name in pending:
            marker["items"][name].update(state="missing", completed_at=None)
        path.write_text(json.dumps(marker))
        before = snapshot(self.ws)
        output = self.cli("--delegated-upgrade", success=False)
        for name in pending:
            self.assertIn(name, output)
        self.assertEqual(snapshot(self.ws), before)

    def test_workspace_and_init_required(self):
        self.grant(str(self.root.parent / "another_ws"))
        before = snapshot(self.ws)
        output = self.cli("--delegated-upgrade", success=False)
        self.assertRegex(output, r"(?i)workspace|工作區")
        self.assertEqual(snapshot(self.ws), before)
        self.grant()
        (self.root / ".herdr-tracks/init.json").unlink()
        before = snapshot(self.ws)
        output = self.cli("--delegated-upgrade", success=False)
        self.assertRegex(output, r"(?i)init|初始化")
        self.assertEqual(snapshot(self.ws), before)

    def test_failed_upgrade_restores_all_installed_files(self):
        self.grant()
        template = self.source / "skills/tdd-workflow-init/templates/ws/AGENTS.md"
        template.write_text(template.read_text() + "\nUpdated guide\n")
        added = self.app / "use/upgrade_fixture"
        added.mkdir()
        module = added / "example.py"
        obstruction = self.root / ".herdr-tracks/app/use/upgrade_fixture"
        for phase in ("install", "check"):
            with self.subTest(phase=phase):
                if phase == "install":
                    obstruction.write_text("existing file")
                    module.write_text("value = 1\n")
                    self.release("1.2.0")
                else:
                    obstruction.unlink()
                    module.write_text("value =\n")
                    self.release("1.3.0")
                before = snapshot(self.ws)
                output = self.cli("--delegated-upgrade", success=False)
                self.assertRegex(output, r"(?i)restored|rolled back|已還原|已復原")
                after = snapshot(self.ws)
                for path, digest in before.items():
                    self.assertEqual(after.get(path), digest, path)
                backup = re.search(r"--restore-upgrade (\w+)", output)
                self.assertIsNotNone(backup, output)
                self.assertEqual(set(after) - set(before),
                                 {f".herdr-tracks/upgrade-{backup.group(1)}{suffix}"
                                  for suffix in (".json", ".failure.json")})
                self.assertFalse(obstruction.is_dir())
                self.assertFalse((self.root / "AGENTS.md").read_text().endswith("Updated guide\n"))

    def test_upgrade_changes_only_delegated_files(self):
        self.grant()
        guide = "skills/tdd-workflow-init/templates/ws/AGENTS.md"
        updates = {
            ".herdr-tracks/app/policy.default.toml": self.app / "policy.default.toml",
            ".agents/skills/tdd-workflow/SKILL.md": self.source / "skills/tdd-workflow/SKILL.md",
            "AGENTS.md": self.source / guide,
        }
        for source in updates.values():
            source.write_text(source.read_text() + "\n# updated\n")
        self.release("1.2.0")
        before = self.state()
        output = self.cli("--delegated-upgrade")
        after = self.state()
        for path in updates:
            self.assertTrue((self.root / path).read_text().endswith("\n# updated\n"), path)
        changed = {path for path in before if after.get(path) != before[path]}
        delegated = {*updates, "CLAUDE.md", ".agents/" + guide, ".herdr-tracks/app/VERSION",
                     ".herdr-tracks/harness.json", ".herdr-tracks/init.json"}
        self.assertLessEqual(changed, {f"{self.root.name}/{path}" for path in delegated})
        backup = re.search(r"--restore-upgrade (\w+)", output)
        self.assertIsNotNone(backup, output)
        records = {f"{self.root.name}/.herdr-tracks/{name}"
                   for name in ("upgrades.jsonl", f"upgrade-{backup.group(1)}.json")}
        self.assertEqual(set(after) - set(before), records)
        log = self.root / ".herdr-tracks/upgrades.jsonl"
        files = json.loads(log.read_text().splitlines()[-1])["files"]
        self.assertLessEqual(set(updates), set(files))
        for path in files:
            key = f"{self.root.name}/{path}"
            self.assertNotEqual(after.get(key), before.get(key), path)

    def test_item_missing_from_delegation_stops_upgrade(self):
        self.grant(allowed=("skills", "hooks", "docs"))
        before = self.state()
        output = self.cli("--delegated-upgrade", success=False)
        self.assertRegex(output, r"\bapp\b|程式")
        self.assertEqual(self.state(), before)

    def test_new_consent_version_stops_upgrade(self):
        self.grant()
        contract = self.app / "shared/init_contract.py"
        source = contract.read_text()
        changed = source.replace('"sandbox-consent": 1', '"sandbox-consent": 2')
        self.assertNotEqual(source, changed)
        contract.write_text(changed)
        self.release("1.2.0")
        before = self.state()
        output = self.cli("--delegated-upgrade", success=False)
        self.assertIn("sandbox-consent", output)
        self.assertEqual(self.state(), before)

    def test_uncommitted_source_is_not_installed(self):
        self.grant()
        policy = self.app / "policy.default.toml"
        policy.write_text(policy.read_text() + "\n# uncommitted\n")
        self.cli("--delegated-upgrade", success=None)
        installed = self.root / ".herdr-tracks/app/policy.default.toml"
        self.assertNotIn("# uncommitted", installed.read_text())

    def test_printed_restore_command_recovers_previous_version(self):
        self.grant()
        added = self.app / "use/upgrade_fixture.py"
        added.write_text("value = 1\n")
        self.release("1.2.0")
        before = snapshot(self.ws)
        output = self.cli("--delegated-upgrade")
        installed = self.root / ".herdr-tracks/app/use/upgrade_fixture.py"
        self.assertTrue(installed.is_file())
        restore = re.search(r"python3 -I [^\n]*--restore-upgrade[^\n]*", output)
        self.assertIsNotNone(restore, output)
        self.cli(command=shlex.split(restore.group()), agent=False, terminal=True)
        after = snapshot(self.ws)
        for path, digest in before.items():
            self.assertEqual(after.get(path), digest, path)
        self.assertFalse(installed.exists())
