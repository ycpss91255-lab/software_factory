import unittest

import _paths  # noqa: F401
import coordinator
from test_coordinator_decide import FakeIO


class DecisionTest(unittest.TestCase):
    def test_cannot_merge_two_issues_into_one_pr(self):
        io = FakeIO()
        with self.assertRaises(ValueError):
            coordinator.decide(io, "issue", 7, "approve", "依 #7", "同意將 #7 和 #8 合併為一個 PR")
        self.assertEqual(io.posted, [])

    def test_no_exception(self):
        for by in ("coordinator", "owner"):
            for text in ("同意將 #7 和 #8 合成一個合集 PR", "允許豁免一個 PR 只能關閉一個 issue 的規則"):
                with self.subTest(by=by, text=text):
                    io = FakeIO()
                    with self.assertRaises(ValueError):
                        coordinator.decide(io, "issue", 7, "approve", "依 #7", text, by=by)
                    self.assertEqual(io.posted, [])
