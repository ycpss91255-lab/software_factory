import unittest

from test_herdr_policy import check_command


class HerdrCases(unittest.TestCase):
    def test_read_arguments(self):
        for command in ("rg -n herdr", "grep -n herdr docs/*.md",
                        "ls /usr/local/bin/herdr", "git log --oneline --grep herdr",
                        "herdr pane run p1 'rg -n herdr'"):
            check_command(self, command, False)
        for command in ("timeout 10 herdr", "env -i herdr", "command herdr"):
            check_command(self, command, True)
