import unittest

from test_go_policy import ROLES, verdict
from test_go_script_policy import SCRIPT, configured
from test_go_wrapper_policy import CONFIG, PREFIX

FORMS = (("go test ", ""), (PREFIX, CONFIG), (f"bash {SCRIPT} ", configured(SCRIPT)))


class GoEqualExpansionPolicy(unittest.TestCase):
    def test_unquoted_variable_after_run(self):
        for role in ROLES:
            for prefix, config in FORMS:
                for flag in ("-run=a$IFS-exec=tool", "-run='a'$IFS-exec=tool", "-run 'a'$IFS-exec=tool"):
                    with self.subTest(role=role, prefix=prefix, flag=flag):
                        command = f"{prefix}{flag} ./calc"
                        self.assertIn(verdict(role, command, config), ("deny", "uncovered"))

    def test_equal_sign_single_quoted(self):
        for role in ROLES:
            for prefix, config in FORMS:
                for flag in ("-run='^TestX$'", "-run='TestA|TestB'"):
                    with self.subTest(role=role, prefix=prefix, flag=flag):
                        self.assertEqual(verdict(role, f"{prefix}{flag} ./calc", config), "allow")
