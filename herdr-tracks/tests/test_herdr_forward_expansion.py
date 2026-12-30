import unittest

from test_herdr_policy import check_command


class HerdrCases(unittest.TestCase):
    def test_forward_expansion(self):
        for command in ("herdr pane run p1 \"herdr machine $'add' target\"",
                        "herdr pane run p1 \"herdr machine $'reconnect' win\"",
                        "herdr pane run p1 'herdr machine {add,target}'",
                        "herdr pane run p1 'herdr machine {reconnect,win}'"):
            check_command(self, command, True)
        check_command(self, "herdr pane run p1 'timeout 5 herdr --version'", False)
        check_command(self, "herdr pane run p1 'python3 -I herdr-tracks/use/lead_run.py'", False)
