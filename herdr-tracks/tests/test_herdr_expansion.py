import unittest

from test_herdr_policy import check_command


class HerdrCases(unittest.TestCase):
    def test_expansion(self):
        for action in ("$'add' target", "$'reconnect' win", "{add,target}"):
            check_command(self, f"herdr machine {action}", True)
        check_command(self, "herdr machine list", False)
