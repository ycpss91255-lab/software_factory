import unittest

from test_herdr_policy import check_command


class HerdrCases(unittest.TestCase):
    def test_lookup(self):
        for command in ("which herdr", "echo herdr", "rg -n herdr | head -n 5",
                        "bash -c 'rg -n herdr'", "herdr pane run p1 'command -v herdr'",
                        "herdr pane run p1 'timeout 5 rg -n herdr'"):
            check_command(self, command, False)
        for command in ("timeout -k 5 10 herdr", "nice -n 5 herdr", "echo ok; herdr",
                        "if true; then herdr; fi", "herdr pane run p1 'nohup herdr'"):
            check_command(self, command, True)
