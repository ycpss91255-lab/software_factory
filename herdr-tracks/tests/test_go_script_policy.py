import json
import unittest

from test_go_policy import ROLES, verdict

SCRIPT = "/work/project_ws/.track/run_go.sh"
ARGS = " ./calc -run '^TestSum$' -count=1"


def configured(script):
    return "[test]\ngo_command = " + json.dumps(["bash", script]) + "\n"


class ScriptPolicy(unittest.TestCase):
    def test_configured_script(self):
        for role in ROLES:
            for prefix in ("", "cd sub && "):
                with self.subTest(role=role, prefix=prefix):
                    self.assertEqual(verdict(role, f"{prefix}bash {SCRIPT}{ARGS}", configured(SCRIPT)), "allow")

    def test_unconfigured_script(self):
        for role in ROLES:
            for config in ("", configured("/work/project_ws/.track/other.sh")):
                for prefix in ("", "cd sub && "):
                    with self.subTest(role=role, config=config, prefix=prefix):
                        self.assertIn(verdict(role, f"{prefix}bash {SCRIPT}{ARGS}", config), ("deny", "uncovered"))
