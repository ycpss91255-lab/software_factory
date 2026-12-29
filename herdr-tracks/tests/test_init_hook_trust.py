import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib

from init_helpers import WsCase, codex_hook_records, init, install_harness, snapshot, trust_codex_hooks, trust_home
from test_init_interact_cli import env_with, run_pty
import use_check


class Terminal(io.StringIO):
    def isatty(self):
        return True


class HookTrustTest(WsCase):
    def setUp(self):
        super().setUp()
        self.config = Path(self.home, ".codex/config.toml")
        self.hooks = Path(self.ws, ".codex/hooks.json")

    def interact(self, answer="y", only=("trust",)):
        output = Terminal()
        init.interact_all(self.ws, Terminal(answer + "\n"), output, home=self.home, only=only, env={})
        return output.getvalue()

    def test_first_confirmation_trusts_selected_repo_and_hooks(self):
        project = Path(self.ws, "project")
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        items = ("target-repo", "trust", "ws-harness")
        preview = self.interact("project\nn", only=items)
        self.interact("project\ny", only=items)
        expected = codex_hook_records(self.ws)
        self.assertTrue(expected)
        self.assertEqual(self.records(), expected)
        projects = json.loads(Path(self.home, ".claude.json").read_text())["projects"]
        self.assertTrue(projects[str(project)]["hasTrustDialogAccepted"])
        self.assertNotIn(os.path.join(self.ws, "src"), projects)
        self.assertIn(f"claude: {project}", preview)

    def test_item_by_item_confirmation_trusts_selected_repo_and_hooks(self):
        project = Path(self.ws, "project")
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        items = ("target-repo", "trust", "ws-harness")
        answers = "project\ne\ny\nproject\ny\n"
        preview = self.interact(answers + "n", only=items)
        self.assertFalse(self.hooks.exists())
        self.interact(answers + "y", only=items)
        expected = codex_hook_records(self.ws)
        self.assertTrue(expected)
        self.assertEqual(self.records(), expected)
        projects = json.loads(Path(self.home, ".claude.json").read_text())["projects"]
        self.assertTrue(projects[str(project)]["hasTrustDialogAccepted"])
        self.assertNotIn(os.path.join(self.ws, "src"), projects)
        self.assertIn(f"claude: {project}", preview)

    def test_skipping_harness_still_trusts_workspace(self):
        self.interact("e\ny\nn\ny", only=("trust", "ws-harness"))
        self.assertFalse(self.hooks.exists())
        self.assertFalse(self.records())
        data = tomllib.loads(self.config.read_text()) if self.config.exists() else {}
        projects = data.get("projects", {})
        self.assertEqual(projects.get(self.ws, {}).get("trust_level"), "trusted")

    def test_only_terminal_consent_can_write_trust(self):
        install_harness(self.ws)
        before = snapshot(self.home)
        self.interact("n")
        self.assertEqual(snapshot(self.home), before)
        env = dict(os.environ, HOME=self.home, CODEX_HOME=str(self.config.parent))
        env.pop("HERDR_TRACKS_AGENT", None)
        result = subprocess.run(
            [sys.executable, "-I", init.__file__, "--ws", self.ws, "--home", self.home,
             "--only", "trust", "--apply", "--yes"],
            env=env, input="y\n", capture_output=True, text=True, timeout=20,
        )
        self.assertIn("trust", result.stdout.lower(), result.stderr)
        self.assertEqual(snapshot(self.home), before, "piped consent changed HOME")

    def records(self):
        data = tomllib.loads(self.config.read_text()) if self.config.exists() else {}
        return {k: v["trusted_hash"] for k, v in data.get("hooks", {}).get("state", {}).items()}

    def gate(self):
        accounts = {role: role for role in ("lead", "builder", "test_writer", "acceptance", "final_reviewer")}
        cfg = {"roles": {"coding": "codex"}, "forge": {"accounts": accounts}}
        return use_check.gate(self.ws, cfg, home=self.home, env={}, logged_in=lambda a, h: True)

    def test_one_confirmation_clears_hook_block_until_content_changes(self):
        self.interact(only=("trust", "ws-harness"))
        expected = codex_hook_records(self.ws)
        self.assertTrue(expected)
        self.assertNotIn("hook_problem", self.gate()[1])
        self.assertEqual(self.records(), expected)
        data = json.loads(self.hooks.read_text())
        data["hooks"]["PreToolUse"][0]["hooks"][0]["command"] += " --changed"
        self.hooks.write_text(json.dumps(data))
        rc, result = self.gate()
        self.assertEqual(rc, 6)
        self.assertTrue(result["hook_problem"])
        self.interact()
        self.assertEqual(self.records(), expected)

    def test_completed_init_no_longer_asks_to_trust_hooks_in_codex(self):
        rc, output = run_pty(["--ws", self.ws, "--home", self.home, "--only", "trust", "--only", "ws-harness"], "y\n")
        self.assertEqual(rc, 0, output)
        expected = codex_hook_records(self.ws)
        self.assertTrue(expected)
        self.assertEqual(self.records(), expected)
        self.assertNotIn("hook_problem", self.gate()[1])
        self.assertNotIn("Trust all", output)

    def test_preview_identifies_new_and_changed_hooks_before_consent(self):
        install_harness(self.ws)
        expected = codex_hook_records(self.ws)
        key = next(iter(expected))
        self.config.parent.mkdir(exist_ok=True)
        old = "sha256:" + "0" * 64
        self.config.write_text(f'[hooks.state."{key}"]\ntrusted_hash = "{old}"\n')
        before = snapshot(self.home)
        preview = self.interact("n")
        self.assertEqual(snapshot(self.home), before)
        self.assertIn(self.ws, preview)
        self.assertIn(str(self.hooks), preview)
        for digest in expected.values():
            self.assertIn(digest, preview)
        self.assertRegex(preview, r"(?i)new|added|新增")
        self.assertRegex(preview, r"(?i)changed|modified|updated|改變|變更|更新|修改")
        self.interact()
        self.assertEqual(self.records(), expected)

    def test_only_product_hooks_are_offered_and_trusted(self):
        install_harness(self.ws)
        expected = codex_hook_records(self.ws)
        data = json.loads(self.hooks.read_text())
        custom = {"type": "command", "command": "echo personal-hook"}
        data["hooks"]["PreToolUse"][0]["hooks"].append(custom)
        self.hooks.write_text(json.dumps(data))
        original = self.hooks.read_bytes()
        personal, = set(codex_hook_records(self.ws).values()) - set(expected.values())
        preview = self.interact("n")
        self.assertNotIn(custom["command"], preview)
        self.assertNotIn(personal, preview)
        self.interact()
        self.assertEqual(self.hooks.read_bytes(), original)
        self.assertEqual(self.records(), expected)
        for digest in expected.values():
            self.assertIn(digest, preview)

    def test_hooks_about_to_be_installed_are_listed_before_the_same_confirmation(self):
        both = ("trust", "ws-harness")
        before = snapshot(self.tmp)
        preview = self.interact("n", only=both)
        self.assertEqual(snapshot(self.tmp), before)
        self.interact(only=both)
        expected = codex_hook_records(self.ws)
        self.assertTrue(expected)
        self.assertIn(str(self.hooks), preview)
        for digest in expected.values():
            self.assertIn(digest, preview)
        self.assertEqual(self.records(), expected)

    def install_previous_version_already_trusted(self):
        install_harness(self.ws)
        data = json.loads(self.hooks.read_text())
        hooks = data["hooks"]["PreToolUse"][0]["hooks"]
        hooks[0]["timeout"] += 1
        hooks.pop()
        self.hooks.write_text(json.dumps(data))
        manifest = Path(self.ws, ".herdr-tracks/harness.json")
        recorded = json.loads(manifest.read_text())
        digest = "sha256:" + hashlib.sha256(self.hooks.read_bytes()).hexdigest()
        recorded["files"][".codex/hooks.json"]["sha256"] = digest
        manifest.write_text(json.dumps(recorded))
        trust_home(self.home, self.ws)

    def test_upgrade_needs_only_one_confirmation_to_trust_the_updated_hooks(self):
        self.install_previous_version_already_trusted()
        previous = codex_hook_records(self.ws)
        self.assertEqual(self.records(), previous)
        self.assertNotIn("hook_problem", self.gate()[1])
        output = self.interact(only=("trust", "ws-harness"))
        expected = codex_hook_records(self.ws)
        pending = {k: v for k, v in expected.items() if previous.get(k) != v}
        self.assertEqual(len(pending), 2)
        self.assertNotIn("hook_problem", self.gate()[1])
        self.assertEqual(self.records(), expected)
        for digest in pending.values():
            self.assertIn(digest, output)

    def test_personal_hook_listed_first_and_existing_user_settings_are_left_alone(self):
        install_harness(self.ws)
        product = set(codex_hook_records(self.ws).values())
        data = json.loads(self.hooks.read_text())
        personal = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo personal-hook"}]}
        data["hooks"]["PreToolUse"].insert(0, personal)
        self.hooks.write_text(json.dumps(data))
        expected = {k: v for k, v in codex_hook_records(self.ws).items() if v in product}
        self.assertEqual(len(expected), len(product))
        other = {"/elsewhere/.codex/hooks.json:stop:0:0": "sha256:" + "1" * 64}
        key, digest = next(iter(other.items()))
        self.config.parent.mkdir()
        self.config.write_text(f'model = "mine"\n\n[hooks.state."{key}"]\ntrusted_hash = "{digest}"\n')
        self.interact()
        self.assertEqual(tomllib.loads(self.config.read_text())["model"], "mine")
        self.assertEqual(self.records(), {**other, **expected})

    def test_items_still_untrusted_after_consent_are_listed_and_keep_dispatch_blocked(self):
        install_harness(self.ws)
        trust_codex_hooks(self.home, self.ws)
        trusted = self.records()
        data = json.loads(self.hooks.read_text())
        hooks = data["hooks"]["PreToolUse"][0]["hooks"]
        hooks[0]["command"] += " --changed"
        hooks.append({"type": "command", "command": "echo personal-hook"})
        self.hooks.write_text(json.dumps(data))
        remaining = {k: v for k, v in codex_hook_records(self.ws).items() if trusted.get(k) != v}
        self.assertEqual(len(remaining), 2)
        _, output = run_pty(["--ws", self.ws, "--home", self.home, "--only", "trust"], "y\n")
        self.assertEqual(self.records(), trusted)
        rc, result = self.gate()
        self.assertEqual(rc, 6)
        self.assertTrue(result["hook_problem"])
        for (key, digest), hook in zip(remaining.items(), (hooks[0], hooks[-1])):
            with self.subTest(hook=hook["command"]):
                self.assertTrue(any(name in output for name in (key, digest, hook["command"])), output)

    def test_init_stays_incomplete_while_product_hooks_are_not_consented(self):
        self.interact()
        install_harness(self.ws)
        before = snapshot(self.home)
        args = ["--ws", self.ws, "--home", self.home, "--only", "trust"]
        piped = subprocess.run([sys.executable, "-I", init.__file__, *args, "--apply", "--yes"],
                               env=env_with(), input="y\n", capture_output=True, text=True, timeout=20)
        for name, (rc, output) in (("declined", run_pty(args, "n\n")), ("piped", (piped.returncode, piped.stdout))):
            with self.subTest(name=name):
                self.assertEqual(snapshot(self.home), before)
                self.assertEqual(rc, 3, output)

    def test_preview_of_a_changed_hook_differs_from_a_never_trusted_one(self):
        install_harness(self.ws)
        trust_codex_hooks(self.home, self.ws)
        key, digest = next(iter(codex_hook_records(self.ws).items()))
        trusted = self.config.read_text()
        record = f'[hooks.state."{key}"]\ntrusted_hash = "{digest}"\n'
        self.assertIn(record, trusted)
        self.config.write_text(trusted.replace(record, ""))
        added = self.interact("n")
        self.config.write_text(trusted.replace(digest, "sha256:" + "0" * 64))
        changed = self.interact("n")
        self.assertNotEqual(added, changed)
        self.assertIn(digest, added)
        self.assertIn(digest, changed)
