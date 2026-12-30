import unittest

from test_herdr_policy import check_command


class ForwardQueryLines(unittest.TestCase):
    def test_allowed_lines_are_not_single_command(self):
        for separator in ("\n", "\r"):
            for first, second in (("echo hi", "herdr machine list"), ("which herdr", "ls"),
                                  ("rg herdr", "ls")):
                check_command(self, f"herdr pane run p1 '{first}'", False)
                check_command(self, f"herdr pane run p1 '{second}'", False)
                check_command(self, f"herdr pane run p1 '{first}{separator}{second}'", True)

    def test_continuation_inside_word(self):
        check_command(self, "herdr pane run p1 'setsid her\\\ndr'", True)
