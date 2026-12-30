import unittest

from test_herdr_policy import check_command


class HerdrForward(unittest.TestCase):
    def test_forward(self):
        for command in ("herdr machine add target", "herdr machine reconnect win", "herdr"):
            check_command(self, f"herdr pane run p1 '{command}'", True)
        for action in ("add", "reconnect"):
            check_command(self, f"sh -c 'herdr pane run p1 \"herdr machine {action} target\"'", True)
        check_command(self, "herdr pane run p1 'herdr machine list'", False)
