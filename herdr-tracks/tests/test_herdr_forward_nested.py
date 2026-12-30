import unittest

from test_herdr_policy import check_command


class HerdrCases(unittest.TestCase):
    def test_forward_nested(self):
        for command in ("herdr pane run p1 'echo $(herdr)'", "herdr pane run p1 '`herdr`'",
                        "herdr pane run p1 'echo \"$(herdr)\"'", "herdr pane run p1 'cat <(herdr)'",
                        "herdr pane run p1 \"bash -c '(herdr)'\""):
            check_command(self, command, True)
        check_command(self, "herdr pane run p1 'echo $(herdr machine list)'", False)
        check_command(self, "herdr pane run p1 'rg -n \"(herdr)\"'", False)
