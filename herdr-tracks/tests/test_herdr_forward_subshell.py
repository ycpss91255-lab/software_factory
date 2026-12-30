import unittest

from test_herdr_policy import check_command


class HerdrCases(unittest.TestCase):
    def test_forward_subshell(self):
        for inner in ("(herdr)", "cd /tmp && (herdr --session s1)",
                      '(herdr machine $"add" target)', "$(command -v herdr)"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
        check_command(self, "herdr pane run p1 '(herdr machine list)'", False)
