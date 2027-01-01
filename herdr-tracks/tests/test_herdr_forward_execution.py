import unittest

from test_herdr_policy import check_command


class ForwardExecution(unittest.TestCase):
    def test_bare_execution(self):
        for inner in ("setsid herdr", "eval herdr", "builtin command herdr",
                      "fish -c herdr", "cmd /c herdr", 'env -S "herdr"',
                      ">out timeout 5 herdr"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)

    def test_queries(self):
        check_command(self, """herdr pane run p1 'env -S "echo herdr"'""", True)
        for inner in ("rg herdr", "which herdr", "echo herdr"):
            check_command(self, f"herdr pane run p1 '{inner}'", False)
