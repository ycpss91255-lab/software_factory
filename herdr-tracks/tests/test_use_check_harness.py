import io
import json
import os
import subprocess
import unittest

from init_helpers import CHAIN_CFG, WsCase, complete_marker

import trust
import use_check
import ws_harness


def git(d, *a):
    return subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a],
                          capture_output=True, text=True, check=True).stdout.strip()


class HarnessGateTest(WsCase):
    def setUp(self):
        super().setUp()
        self.src = os.path.join(self.ws, "src")
        os.makedirs(self.src)
        git(self.src, "init", "-q", "-b", "main")
        complete_marker(self.ws)

    def gate(self):
        err = io.StringIO()
        rc, res = use_check.gate(self.ws, CHAIN_CFG, err=err, home=self.home, env={}, logged_in=lambda a, h: True)
        return rc, res, err.getvalue()

    def p(self, *parts):
        return os.path.join(self.ws, *parts)

    def trust_all(self):
        bdir = os.path.join(self.tmp, "bak")
        for path in trust.ws_targets(self.ws):
            trust.apply(self.home, trust.plan(self.home, path, trust.ws_kinds(self.ws, path)), backup_dir=bdir)

    def assert_blocked(self, *words):
        rc, res, _ = self.gate()
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT, res)
        text = " ".join(res["problems"])
        for w in words:
            self.assertIn(w, text)
        return res

    def test_complete_ws_passes(self):
        rc, res, _ = self.gate()
        self.assertIsNone(rc, res)

    def test_each_missing_ws_harness_file_blocks(self):
        for rel in ("AGENTS.md", "CLAUDE.md", os.path.join(".claude", "skills"), ws_harness.CLAUDE_SETTINGS,
                    ws_harness.CODEX_HOOKS, ws_harness.AGY_HOOKS,
                    os.path.join(".agents", "skills", "tdd-workflow", "SKILL.md"),
                    os.path.join(".agents", "skills", "tdd-workflow-init", "SKILL.md")):
            with self.subTest(rel=rel):
                path = self.p(rel)
                keep = path + ".keep"
                os.rename(path, keep)
                try:
                    self.assert_blocked(rel)
                finally:
                    os.rename(keep, path)

    def test_missing_app_blocks(self):
        os.rename(self.p(".herdr-tracks", "app"), self.p(".herdr-tracks", "app-old"))
        self.assert_blocked(os.path.join(".herdr-tracks", "app"))

    def test_skill_in_target_repo_blocks(self):
        d = os.path.join(self.src, ".agents", "skills", "tdd-workflow")
        os.makedirs(d)
        open(os.path.join(d, "SKILL.md"), "w").close()
        self.assert_blocked(os.path.join(".agents", "skills", "tdd-workflow"))

    def test_herdr_tracks_hook_in_target_repo_settings_blocks(self):
        os.makedirs(os.path.join(self.src, ".claude"))
        with open(os.path.join(self.src, ".claude", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
                {"type": "command", "command": 'python3 -I "$CLAUDE_PROJECT_DIR"/herdr-tracks/hooks/gh_explicit_account.py'}]}]}}, f)
        self.assert_blocked(os.path.join(".claude", "settings.json"))

    def test_skills_link_in_target_repo_blocks(self):
        os.makedirs(os.path.join(self.src, ".claude"))
        os.symlink(self.p(".agents", "skills"), os.path.join(self.src, ".claude", "skills"))
        self.assert_blocked(os.path.join(".claude", "skills"))

    def test_software_factory_target_is_exempt_from_the_in_repo_check(self):
        os.makedirs(os.path.join(self.src, "herdr-tracks"))
        with open(os.path.join(self.src, "herdr-tracks", "VERSION"), "w") as f:
            f.write("0.0.0\n")
        d = os.path.join(self.src, ".agents", "skills", "tdd-workflow")
        os.makedirs(d)
        open(os.path.join(d, "SKILL.md"), "w").close()
        rc, res, _ = self.gate()
        self.assertIsNone(rc, res)

    def sf_target(self):
        os.makedirs(os.path.join(self.src, "herdr-tracks"))
        with open(os.path.join(self.src, "herdr-tracks", "VERSION"), "w") as f:
            f.write("0.0.0\n")
        d = os.path.join(self.src, "skills", "tdd-workflow")
        os.makedirs(d)
        open(os.path.join(d, "SKILL.md"), "w").close()

    def test_software_factory_target_without_harness_passes(self):
        self.sf_target()
        rc, res, _ = self.gate()
        self.assertIsNone(rc, res)

    def test_software_factory_target_with_skill_in_agents_dir_blocks(self):
        self.sf_target()
        d = os.path.join(self.src, ".agents", "skills", "tdd-workflow")
        os.makedirs(d)
        open(os.path.join(d, "SKILL.md"), "w").close()
        self.assert_blocked(os.path.join(".agents", "skills", "tdd-workflow"))

    def test_software_factory_target_with_repo_hook_blocks(self):
        self.sf_target()
        os.makedirs(os.path.join(self.src, ".claude"))
        with open(os.path.join(self.src, ".claude", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
                {"type": "command", "command": 'python3 -I "$CLAUDE_PROJECT_DIR"/herdr-tracks/hooks/gh_explicit_account.py'}]}]}}, f)
        self.assert_blocked(os.path.join(".claude", "settings.json"))

    def test_hook_using_claude_project_dir_blocks(self):
        for rel in (ws_harness.CLAUDE_SETTINGS, ws_harness.CODEX_HOOKS):
            with self.subTest(rel=rel):
                with open(self.p(rel), encoding="utf-8") as f:
                    good = f.read()
                with open(self.p(rel), "w", encoding="utf-8") as f:
                    json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
                        {"type": "command", "command": 'python3 -I "$CLAUDE_PROJECT_DIR"/herdr-tracks/hooks/x.py'}]}]}}, f)
                try:
                    self.assert_blocked("CLAUDE_PROJECT_DIR", rel)
                finally:
                    with open(self.p(rel), "w", encoding="utf-8") as f:
                        f.write(good)

    def test_hook_pointing_at_a_missing_program_blocks(self):
        os.unlink(self.p(".herdr-tracks", "app", "hooks", "gh_explicit_account.py"))
        self.assert_blocked("gh_explicit_account.py")

    def test_relative_hook_path_blocks(self):
        with open(self.p(ws_harness.AGY_HOOKS), "w", encoding="utf-8") as f:
            json.dump({"h": {"PreToolUse": [{"matcher": "run_command", "hooks": [
                {"type": "command", "command": "python3 -I herdr-tracks/hooks/gh_explicit_account.py"}]}]}}, f)
        self.assert_blocked(ws_harness.AGY_HOOKS)

    def test_unparsable_hook_settings_block(self):
        with open(self.p(ws_harness.CODEX_HOOKS), "w", encoding="utf-8") as f:
            f.write("{bad")
        self.assert_blocked(ws_harness.CODEX_HOOKS)

    def test_outdated_block_with_a_missing_harness_gives_the_init_hint_once(self):
        complete_marker(self.ws, skill_version="0.0.1")
        os.unlink(self.p("AGENTS.md"))
        rc, res = use_check.gate(self.ws, dict(CHAIN_CFG, init={"outdated": "block"}), err=io.StringIO(), home=self.home,
                                 env={}, logged_in=lambda a, h: True)
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
        self.assertEqual(res["hint"].count("tdd-workflow-init"), 1, res["hint"])

    def test_missing_trust_records_only_warn(self):
        rc, res, err = self.gate()
        self.assertIsNone(rc, res)
        text = " ".join(res["warnings"])
        for needle in ("claude", "codex", "agy", self.ws, self.src):
            self.assertIn(needle, text)

    def test_trusted_ws_has_no_folder_trust_warning(self):
        self.trust_all()
        rc, res, _ = self.gate()
        self.assertIsNone(rc, res)
        self.assertFalse([w for w in res["warnings"] if "folder trust" in w], res["warnings"])

    def test_missing_codex_hook_trust_only_warns_and_disappears_once_trusted(self):
        self.trust_all()
        _, res, _ = self.gate()
        self.assertTrue([w for w in res["warnings"] if "Trust all" in w], res["warnings"])
        cfg = os.path.join(self.home, ".codex", "config.toml")
        with open(cfg, "a", encoding="utf-8") as f:
            f.write(f'\n[hooks.state."{ws_harness.codex_hook_keys(self.ws)[0]}"]\ntrusted_hash = "sha256:x"\n')
        _, res, _ = self.gate()
        self.assertFalse([w for w in res["warnings"] if "Trust all" in w], res["warnings"])


if __name__ == "__main__":
    unittest.main()
