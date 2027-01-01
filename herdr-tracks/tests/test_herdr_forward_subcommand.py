import unittest

from test_herdr_policy import check_command


class ForwardSubcommand(unittest.TestCase):
    def test_query_only(self):
        for inner in ("herdr --version", "herdr --help"):
            check_command(self, f"herdr pane run p1 '{inner}'", False)
        for inner in ("herdr pane run p2 ls", "herdr agent start worker"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
