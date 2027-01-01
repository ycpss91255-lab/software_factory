import unittest

from test_herdr_policy import check_command


class HerdrWrapper(unittest.TestCase):
    def test_wrapper(self):
        for action in ("add", "reconnect"):
            check_command(self, f"timeout 10 herdr machine {action} target", True)
