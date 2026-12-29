import unittest

from test_go_lint import COMMAND, lint

UNDEFINED = "calc/sum_test.go:5:8: undefined: Sum"
BUILD = UNDEFINED + "\n  FAIL calc [build failed]"


class GoBuildLint(unittest.TestCase):
    def test_missing_symbol(self):
        result = lint(COMMAND, BUILD)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_other_build_errors(self):
        for output in (UNDEFINED, "FAIL calc [build failed]", BUILD.replace("_test.go", ".go"),
                       BUILD.replace("undefined: Sum", "syntax error: unexpected }"),
                       BUILD.replace("undefined: Sum", "no required module provides package calc")):
            with self.subTest(output=output):
                self.assertEqual(lint(COMMAND, output).returncode, 1)
