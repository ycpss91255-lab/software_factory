import unittest

from test_herdr_policy import check_command


class ForwardBoundary(unittest.TestCase):
    def test_herdr_word_in_path(self):
        for name in ("herdr-tracks", "pre-herdr", "herdr_1", "_herdr", "herdr2", "2herdr"):
            check_command(self, f"herdr pane run p1 'ls /usr/bin/{name}'", False)
        check_command(self, "herdr pane run p1 'ls /usr/bin/herdr'", True)
