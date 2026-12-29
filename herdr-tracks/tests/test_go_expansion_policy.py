import unittest

from test_go_policy import ROLES, verdict
from test_go_script_policy import SCRIPT, configured
from test_go_wrapper_policy import CONFIG, PREFIX


class GoExpansionPolicy(unittest.TestCase):
    def test_run_shell_expansion(self):
        unsafe = ("{a,-exec=tool}", "a$IFS-exec=tool", "<(id)", ">(id)",
                  "*", "Test?", "[AB]", '"$pattern"')
        for prefix, config in (("go test ", ""), (PREFIX, CONFIG),
                               (f"bash {SCRIPT} ", configured(SCRIPT))):
            for pattern in unsafe:
                with self.subTest(prefix=prefix, pattern=pattern):
                    command = prefix + "./calc -run " + pattern
                    self.assertIn(verdict("test_writer", command, config), ("deny", "uncovered"))

    def test_single_quoted_patterns(self):
        for role in ROLES:
            for prefix, config in (("go test ", ""), (PREFIX, CONFIG),
                                   (f"bash {SCRIPT} ", configured(SCRIPT))):
                for pattern in ("'^TestX$'", "'TestA|TestB'"):
                    with self.subTest(role=role, prefix=prefix, pattern=pattern):
                        command = prefix + "./calc -run " + pattern
                        self.assertEqual(verdict(role, command, config), "allow")
