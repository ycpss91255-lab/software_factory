import unittest

from test_go_lint import FAIL, lint

VALID = ("go test -run=TestSum ./calc", "go test ./calc -run '^TestSum$' -timeout=5s -tags=unit,integration")
INVALID = ("GOFLAGS=-exec=tool go test ./calc", "go test golang.org/x/net/html", "go test all", "go test std",
           "go test ./calc golang.org/x/net/html")


class GoForms(unittest.TestCase):
    def test_equal_sign_and_order(self):
        for command in VALID:
            with self.subTest(command=command):
                result = lint(command, FAIL)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_environment_and_outside_packages(self):
        for command in INVALID:
            with self.subTest(command=command):
                self.assertEqual(lint(command, FAIL).returncode, 1)
