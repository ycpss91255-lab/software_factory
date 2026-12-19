import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"


class ProtectTests(unittest.TestCase):
    def test_workspace_creation_requires_user_consent_for_all_agents(self):
        commands = (
            "herdr workspace create --label demo",
            """herdr 'workspace' "create" --label demo""",
            "bash -c 'herdr workspace create --label demo'",
            "herdr --machine m workspace create --label demo",
            "printf 'y\\n' | herdr workspace create --label demo",
            "printf 'y\\n' | script -qec 'herdr workspace create --label demo' /dev/null",
            "printf 'y\\n' | script -qec'herdr workspace create --label demo' /dev/null",
        )
        env = dict(os.environ, HERDR_TRACKS_AGENT="1")
        env.pop("HERDR_TRACKS_ISSUE", None)
        for issue in (None, "690"):
            if issue:
                env["HERDR_TRACKS_ISSUE"] = issue
            for command in commands:
                with self.subTest(issue=issue, command=command):
                    event = {"tool_name": "Bash", "tool_input": {"command": command}}
                    result = subprocess.run([sys.executable, "-I", str(HOOK)], env=env,
                                            input=json.dumps(event), text=True, capture_output=True)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, r"(?i)space.*(使用者同意|user consent)")

    def test_workspace_creation_denied_for_agent_without_pane_marker(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_TRACKS_", "CODEX_", "CLAUDE"))}
        env["CLAUDECODE"] = "1"

        def run_hook(command):
            event = {"tool_name": "Bash", "tool_input": {"command": command}}
            return subprocess.run([sys.executable, "-I", str(HOOK)], env=env,
                                  input=json.dumps(event), text=True, capture_output=True)

        listed = run_hook("herdr workspace list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        created = run_hook("herdr workspace create --label demo")
        self.assertEqual(created.returncode, 2, created.stderr)
        self.assertRegex(created.stderr, r"(?i)space.*(使用者同意|user consent)")

    def assert_unmarked_creation_denied(self, commands):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_TRACKS_", "CODEX_", "CLAUDE"))}
        for command in commands:
            with self.subTest(command=command):
                event = {"tool_name": "Bash", "tool_input": {"command": command}}
                result = subprocess.run([sys.executable, "-I", str(HOOK)], env=env,
                                        input=json.dumps(event), text=True, capture_output=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, r"(?i)space.*(使用者同意|user consent)")

    def test_workspace_creation_denied_after_another_denied_or_grouped_command(self):
        self.assert_unmarked_creation_denied((
            "git push origin main; herdr workspace create --label demo",
            "(herdr workspace create --label demo)",
        ))

    def test_workspace_creation_denied_when_shell_option_values_precede_command(self):
        self.assert_unmarked_creation_denied((
            "bash -o pipefail -c 'herdr workspace create --label demo'",
            "script /dev/null -qec 'herdr workspace create --label demo'",
        ))

    def assert_verdicts(self, expected, commands):
        self.assertTrue(HOOK.is_file(), "保護 hook 尚未提供 decide(command)")
        spec = importlib.util.spec_from_file_location("policy_guard", HOOK)
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        for command in commands:
            with self.subTest(command=command):
                verdict, reason = guard.decide(command)
                self.assertEqual(verdict, expected)
                if verdict == "deny":
                    self.assertTrue(reason)
                    self.assertNotIn("<private>", reason)

    def test_merge(self):
        self.assert_verdicts("deny", (
            'GH_TOKEN=$(gh auth token --user demo) gh pr merge 1 --admin --merge',
            '/usr/bin/gh pr merge --admin=true',
        ))
        self.assert_verdicts("allow", ('gh pr merge --merge', 'gh pr create'))

    def test_push(self):
        self.assert_verdicts("deny", (
            'git push origin agent', 'git push origin main',
            'git push origin HEAD:refs/heads/agent',
            'git push origin HEAD:heads/agent',
            'git push origin HEAD:heads/main',
            'git push --repo=origin --delete main',
            'git push origin --all', 'git push origin --mirror',
            'git push origin --force feat/demo',
            'git push -uf origin feat/demo',
            'git push origin --force-with-lease=feat/demo',
            'git push origin +HEAD:feat/demo',
        ))
        self.assert_verdicts("allow", (
            'git push -u origin feat/demo',
            'git push origin main:refs/heads/feat/demo',
            'git push origin refs/tags/main',
            'git push origin HEAD:tags/main',
        ))

    def test_wrapped_push(self):
        protected = "git push origin main"
        self.assert_verdicts("deny", (
            f"command {protected}",
            f"sudo {protected}",
            f"sudo -n -- command {protected}",
            f"xargs {protected}",
            f"nohup {protected}",
            f"time -p {protected}",
            'printf "%s" "$(printf %s"',
            f"bash -c '{protected}'",
            f"sh -c '{protected}'",
            f'printf "%s" "$({protected})"',
            f'printf "%s" "`{protected}`"',
        ))
        self.assert_verdicts("allow", (
            "command git push origin feat/demo",
            "nohup git push origin feat/demo",
            "time -p git push origin feat/demo",
            "bash -c 'git push origin feat/demo'",
            f"printf '%s' '$({protected})'",
            f"printf '%s' '`{protected}`'",
        ))

    def test_unsupported_substitution(self):
        self.assert_verdicts("deny", (
            'printf "%s" "$( (printf %s hello) )"',
            'printf "%s" "`(printf %s hello)`"',
        ))
        self.assert_verdicts("allow", ('printf "%s" "$(printf %s \'(hello)\')"',))

    def test_shell_groups(self):
        self.assert_verdicts("deny", (
            "(printf hello)", "{ printf hello; }",
            "cat <(printf hello)", "cat >(printf hello)",
        ))
        self.assert_verdicts("allow", ("printf '%s' '(hello) {hello}'",))

    def test_additional_wrappers(self):
        protected = "git push origin main"
        self.assert_verdicts("deny", (
            f'exec {protected}', f'eval "{protected}"',
            f'timeout 30 {protected}', f'nice {protected}',
            f'stdbuf -o0 {protected}', f'zsh -c "{protected}"',
            f'dash -c "{protected}"',
        ))
        self.assert_verdicts("allow", (
            'exec printf hello', 'eval "printf hello"',
            'timeout 30 printf hello', 'dash -c "printf hello"',
        ))

    def test_shell_prefixes(self):
        protected = "git push origin main"
        self.assert_verdicts("deny", (
            f"if true; then {protected}; fi",
            f"while false; do {protected}; done",
            f"! {protected}",
        ))
        self.assert_verdicts("allow", ("if true; then printf hello; fi",))

    def test_dynamic_push(self):
        self.assert_verdicts("deny", (
            '$c --version', "$'printf' hello", 'git push origin "$branch"',
        ))
        self.assert_verdicts("allow", ('printf "%s" "$value"',))

    def test_api_urls(self):
        self.assert_verdicts("deny", (
            'gh api https://api.example.invalid/repos/demo/repo/rulesets',
            'gh api https://git.example.invalid/api/v3/repos/demo/repo/settings',
        ))
        self.assert_verdicts("allow", (
            'gh api https://api.example.invalid/repos/demo/repo/pulls',
        ))

    def test_pr_repo_option(self):
        self.assert_verdicts("deny", (
            'gh pr -R demo/repo merge 1 --admin',
            'gh pr --repo=demo/repo merge 1 --admin',
        ))
        self.assert_verdicts("allow", (
            'gh pr --repo demo/repo merge 1 --merge',
            'gh pr -R=demo/repo view 1',
        ))

    def test_push_option_prefixes(self):
        self.assert_verdicts("deny", (
            'git push origin --al', 'git push origin --mirr',
            'git push origin --branc', 'git push origin --forc feat/demo',
            'git push origin --force-w feat/demo',
        ))
        self.assert_verdicts("allow", ('git push origin --atomic feat/demo',))

    def test_push_redirection(self):
        protected = "git push origin main"
        self.assert_verdicts("deny", (
            f"{protected}>/dev/null", f"{protected}>>/dev/null",
            f"{protected}2>/dev/null", f"{protected}</dev/null",
        ))
        self.assert_verdicts("allow", ("git push origin 'feat/a>b'",))

    def test_push_repo_prefix(self):
        self.assert_verdicts("deny", (
            'git push --rep=origin main',
            'git push --rep origin refs/heads/agent',
        ))
        self.assert_verdicts("allow", (
            'git push --rep=origin feat/demo',
            'git push --rep origin feat/demo',
        ))

    def test_api(self):
        self.assert_verdicts("deny", (
            'gh api -X PATCH repos/demo/<private>',
            'gh api --method=PUT repos/demo/<private>',
            'gh api -XDELETE repos/demo/<private>/branches/main/protection',
            'gh api repos/demo/<private>/rulesets?includes_parents=true',
            'gh api /orgs/<private>/rulesets',
            'gh api repos/demo/<private>/settings',
            'gh api repos/demo/<private> --raw-field archived=true',
        ))
        self.assert_verdicts("allow", (
            'gh api --method GET repos/demo/repo',
            'gh api repos/demo/repo/pulls',
        ))
