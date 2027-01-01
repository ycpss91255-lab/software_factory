import unittest

from test_herdr_policy import check_command


class ForwardLines(unittest.TestCase):
    def test_herdr_at_line_boundary(self):
        for separator in ("\n", "\r"):
            for first, second in (("echo hi", "herdr"), ("herdr", "ls"),
                                  ("echo hi", "herdr machine {add,target}")):
                check_command(self, f"herdr pane run p1 '{first}{separator}{second}'", True)

    def test_multiline_without_herdr(self):
        for separator in ("\n", "\r"):
            check_command(self, f"herdr pane run p1 'echo hi{separator}ls'", False)
