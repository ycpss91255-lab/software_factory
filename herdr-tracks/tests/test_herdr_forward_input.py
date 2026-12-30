import unittest

from test_herdr_policy import check_command


class ForwardInput(unittest.TestCase):
    def test_piped_shell(self):
        for shell in ("sh", "bash"):
            check_command(self, f"herdr pane run p1 'echo herdr | {shell}'", True)
        check_command(self, "herdr pane run p1 'echo herdr | head -n 1'", False)
