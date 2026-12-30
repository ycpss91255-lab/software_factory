import unittest

from test_herdr_policy import check_command


class HerdrCases(unittest.TestCase):
    def test_wrapped_forward(self):
        for inner in ("timeout 5 herdr", "env -i herdr", "command herdr",
                      "timeout 5 herdr machine --session s1 add target"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
        check_command(self, "herdr pane run p1 'timeout 5 herdr machine list'", False)
