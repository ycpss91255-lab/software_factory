import json
import os
import shlex
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401
import ws_harness  # noqa: E402

HOOK = os.path.join(HERE, "..", "hooks", "gh_explicit_account.py")
WS = "/w/demo_ws"


def agy_argv():
    entry = ws_harness.agy_hooks(WS)[ws_harness.AGY_HOOK_NAME]["PreToolUse"]
    self_hooks = [h for g in entry if g["matcher"] == "run_command" for h in g["hooks"]]
    argv = shlex.split(self_hooks[0]["command"])
    script = [i for i, a in enumerate(argv) if a.endswith("gh_explicit_account.py")][0]
    return [sys.executable] + argv[1:script] + [HOOK] + argv[script + 1:]


def payload(command, tool="run_command"):
    return {"conversationId": "c1", "hookEventName": "PreToolUse", "cwd": WS, "stepIdx": 3,
            "toolCall": {"id": "call_1", "name": tool, "args": {"CommandLine": command, "WaitMsBeforeAsync": 5000}}}


def run(data, agent=True, token_env=False):
    env = {k: v for k, v in os.environ.items() if k not in ("HERDR_TRACKS_AGENT", "GH_TOKEN")}
    if agent:
        env["HERDR_TRACKS_AGENT"] = "1"
    if token_env:
        env["GH_TOKEN"] = "fake"
    text = data if isinstance(data, str) else json.dumps(data)
    p = subprocess.run(agy_argv(), input=text, capture_output=True, text=True, env=env, timeout=30)
    return p.returncode, p.stdout


class AgyHookTest(unittest.TestCase):
    def assert_denied(self, rc, out):
        self.assertEqual(rc, 0)
        self.assertTrue(out.strip(), "hook 沒有在 stdout 輸出 agy 會採用的 decision")
        d = json.loads(out)
        self.assertEqual(d["decision"], "deny")
        self.assertTrue(d.get("reason"))
        self.assertEqual(set(d), {"decision", "reason"})

    def test_gh_without_explicit_account_is_denied_in_a_form_agy_honors(self):
        rc, out = run(payload("gh pr view 3"))
        self.assert_denied(rc, out)
        self.assertIn("GH_TOKEN=$(gh auth token --user", json.loads(out)["reason"])

    def test_unsetting_the_token_is_denied(self):
        self.assert_denied(*run(payload("env -u GH_TOKEN gh pr view 3"), token_env=True))

    def test_allowed_commands_leave_the_decision_to_agy(self):
        for cmd in ("ls -la", "GH_TOKEN=$(gh auth token --user a) gh pr view 3"):
            with self.subTest(cmd=cmd):
                rc, out = run(payload(cmd))
                self.assertEqual((rc, out.strip()), (0, ""))
        rc, out = run(payload("gh pr view 3"), token_env=True)
        self.assertEqual((rc, out.strip()), (0, ""))

    def test_outside_an_agent_pane_nothing_is_decided(self):
        self.assertEqual(run(payload("gh pr view 3"), agent=False), (0, ""))

    def test_broken_input_fails_closed(self):
        for data in ("{not json", "[]", {"toolCall": []}, {"toolCall": {"name": "run_command", "args": []}},
                     payload(None), {"hookEventName": "PreToolUse"}):
            with self.subTest(data=data):
                self.assert_denied(*run(data))

    def test_unknown_tool_name_fails_closed(self):
        for tool in ("view_file", "", None):
            with self.subTest(tool=tool):
                self.assert_denied(*run(payload("ls", tool=tool)))

    def test_claude_and_codex_hooks_keep_the_exit_code_contract(self):
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_TRACKS_AGENT", "GH_TOKEN")}
        env["HERDR_TRACKS_AGENT"] = "1"
        argv = shlex.split(ws_harness.claude_settings(WS)["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        argv = [sys.executable] + argv[1:-1] + [HOOK]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "gh pr view 3"}}),
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual((p.returncode, p.stdout), (2, ""))


if __name__ == "__main__":
    unittest.main()
