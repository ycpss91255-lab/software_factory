import unittest

from test_herdr_policy import check_command


class ForwardOptions(unittest.TestCase):
    def test_wrapper_options(self):
        for inner in ("setsid -w herdr", "env -Sherdr", "env --split-string=herdr",
                      "2>/dev/null env -i herdr", "watch herdr"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
        check_command(self, "herdr pane run p1 '2>/dev/null rg herdr'", False)
