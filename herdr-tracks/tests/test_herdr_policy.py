import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import _paths  # noqa: F401
import policy


def check_command(case, command, denied, role="coordinator"):
    with case.subTest(command=command, role=role, entry="policy"):
        verdict, reason = policy.decide_command(policy.load(), role, command, {})
        case.assertEqual(verdict, "deny" if denied else "allow", reason)
    hook = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"
    event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
             "tool_input": {"command": command}}
    for agent in (True, False):
        with case.subTest(command=command, role=role, agent=agent):
            env = {"PATH": os.defpath}
            if agent:
                env.update(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role)
            result = subprocess.run([sys.executable, "-I", str(hook)], env=env,
                                    input=json.dumps(event), text=True, capture_output=True)
            case.assertEqual(result.returncode, 2 if denied else 0, result.stderr)
            if denied:
                case.assertIn("herdr", result.stderr)


class HerdrPolicy(unittest.TestCase):
    def test_manual_commands(self):
        for role in ("coordinator", "admin", "lead", "supervisor", "builder",
                     "tester", "reviewer", "researcher", "test_writer"):
            for command in ("herdr", "herdr machine add target", "herdr machine reconnect win"):
                check_command(self, command, True, role)

    def test_information(self):
        for command in ("herdr machine list", "herdr --help", "herdr --version"):
            check_command(self, command, False)
