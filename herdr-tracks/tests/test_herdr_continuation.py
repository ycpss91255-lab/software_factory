import unittest

from test_herdr_policy import check_command


class HerdrContinuation(unittest.TestCase):
    def test_continuation(self):
        for command in ("herdr machine \\\nadd target", "herdr machine \\\nreconnect win",
                        "herdr \\\nmachine \\\nadd target"):
            check_command(self, command, True)
        check_command(self, "herdr machine \\\nlist", False)
