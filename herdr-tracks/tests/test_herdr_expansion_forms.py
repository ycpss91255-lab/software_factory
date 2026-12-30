import unittest

from test_herdr_policy import check_command


class HerdrCases(unittest.TestCase):
    def test_expansion_forms(self):
        for command in ('herdr machine $"add" target', 'herdr machine $"reconnect" win',
                        "herdr machine a{dd,} target", "herdr machine {reconnect,win}",
                        "herdr {machine,add,target}"):
            check_command(self, command, True)
        check_command(self, "herdr machine list", False)
