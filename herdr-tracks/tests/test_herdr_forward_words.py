import unittest

from test_herdr_policy import check_command


class ForwardWords(unittest.TestCase):
    def test_unquoted_command(self):
        for inner in ("rg -n herdr", "herdr machine list"):
            check_command(self, f"herdr pane run p1 {inner}", False)
        for inner in ("herdr", "timeout 5 herdr", "herdr machine add target"):
            check_command(self, f"herdr pane run p1 {inner}", True)
