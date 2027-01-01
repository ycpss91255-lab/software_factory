import unittest

from test_herdr_policy import check_command


class ForwardBoundary(unittest.TestCase):
    def test_herdr_word_in_path(self):
        for name in ("herdr-tracks", "herdr_1", "herdr2"):
            check_command(self, f"herdr pane run p1 'ls /usr/bin/{name}'", False)
        check_command(self, "herdr pane run p1 'ls /usr/bin/herdr'", True)

    def test_text_before_herdr(self):
        for name in ("pre-herdr", "_herdr", "2herdr"):
            check_command(self, f"herdr pane run p1 'ls /usr/bin/{name}'", True)
