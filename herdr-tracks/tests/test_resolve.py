import json
import os
import subprocess
import sys
import unittest

import _paths  # noqa: F401

TOOLS = os.path.join(os.path.dirname(__file__), "..", "use")
sys.path.insert(0, TOOLS)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "shared"))
import roles  # noqa: E402

CFG = {"forge": {"accounts": {"admin": "a", "supervisor": "s", "lead": "l", "builder": "b"}}}
TOML = """
[roles]
coding = "codex"
[forge.accounts]
admin = "a"
supervisor = "s"
lead = "l"
builder = "b"
"""


class ResolveAllTest(unittest.TestCase):
    def test_contains_roles_accounts_and_start_args(self):
        r = roles.resolve_all(CFG)
        self.assertEqual(r["roles"]["coding"], "codex")
        self.assertEqual(r["accounts"]["reviewer"], "s")
        self.assertEqual(r["separation_violations"], [])
        self.assertEqual(r["start_args"]["codex"], ["-s", "workspace-write", "-a", "on-request", "--no-daemon", "-c", "check_for_update_on_startup=false",
                         "-c", "notice.hide_rate_limit_model_nudge=true"])
        self.assertEqual(r["start_args"]["claude"], ["--permission-mode", "auto", "-n", "{name}",
                                                  "--settings", '{"promptSuggestionEnabled":false}'])
        self.assertEqual(r["start_args"]["agy"], [])

    def test_violation_reported(self):
        cfg = {"forge": {"accounts": {"supervisor": "x", "builder": "x"}}}
        v = roles.resolve_all(cfg)["separation_violations"]
        self.assertIn(["builder", "supervisor", "x"], v)

    def test_bad_agent_raises(self):
        with self.assertRaises(ValueError):
            roles.resolve_all({"roles": {"coding": "gpt"}})


class CliTest(unittest.TestCase):
    def run_cli(self, toml):
        d = _paths.tmpdir()
        p = os.path.join(d, "c.toml")
        with open(p, "w") as f:
            f.write(toml)
        return subprocess.run([sys.executable, "-I", os.path.join(TOOLS, "roles.py"), p],
                              capture_output=True, text=True)

    def test_cli_prints_json_exit_0(self):
        r = self.run_cli(TOML)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["accounts"]["builder"], "b")

    def test_cli_exit_1_on_violation(self):
        r = self.run_cli(TOML.replace('builder = "b"', 'builder = "s"'))
        self.assertEqual(r.returncode, 1)
        self.assertTrue(json.loads(r.stdout)["separation_violations"])

    def test_cli_exit_2_on_bad_config(self):
        r = self.run_cli('[roles]\ncoding = "gpt"\n')
        self.assertEqual(r.returncode, 2)
        self.assertIn("error", json.loads(r.stdout))


if __name__ == "__main__":
    unittest.main()
