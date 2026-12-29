import unittest

from test_go_lint import FAIL
from test_go_replay import replay


class MissingGo(unittest.TestCase):
    def test_missing_go(self):
        status, output, _ = replay(self, FAIL, FAIL, tool=None)
        self.assertNotEqual(status, 0, output)
        reason = r"找不到|未安裝|未找到|缺少|不存在|無法執行|not found|no such file"
        self.assertRegex(output, rf"(?i)(?:{reason}).*go|go.*(?:{reason})")
