import unittest

from test_go_lint import INVALID
from test_go_policy import ROLES, verdict
from test_go_script_policy import configured


class ScriptArguments(unittest.TestCase):
    def test_restrict_configured_script(self):
        for role in ROLES:
            for script in ("/work/project_ws/.track/go_test.sh", "/work/project_ws/.track/run_go.sh"):
                for args in INVALID:
                    with self.subTest(role=role, script=script, args=args):
                        self.assertIn(verdict(role, f"bash {script} {args}", configured(script)), ("deny", "uncovered"))
