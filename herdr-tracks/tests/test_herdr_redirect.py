import unittest

from test_herdr_policy import check_command


class HerdrRedirect(unittest.TestCase):
    def test_redirect(self):
        for command in ("herdr 2>/dev/null", "herdr 2>&1",
                        "herdr machine 2>/dev/null add",
                        "herdr 2>/dev/null machine reconnect",
                        "herdr 2> /dev/null machine add",
                        "herdr machine 2> /dev/null reconnect"):
            check_command(self, command, True)
