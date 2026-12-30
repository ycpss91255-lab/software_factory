import unittest

from test_herdr_policy import check_command


class ForwardSplitWord(unittest.TestCase):
    def test_split_word(self):
        for inner in ('setsid her"dr"', "setsid her\\dr"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
