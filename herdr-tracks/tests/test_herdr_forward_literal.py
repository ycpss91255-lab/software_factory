import unittest

from test_herdr_policy import check_command


class ForwardLiteral(unittest.TestCase):
    def test_literal_arguments(self):
        check_command(self, "herdr pane run p1 'rg -n \"herdr; x | y > z\"'", False)
        for inner in ("rg herdr > out", "echo herdr $HOME", "rg herdr {a,b}",
                      "rg herdr \\\ndocs"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
