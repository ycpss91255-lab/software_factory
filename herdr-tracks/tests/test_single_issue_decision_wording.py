import unittest

import _paths  # noqa: F401
import coordinator
from test_coordinator_decide import FakeIO


class DecisionWordingTest(unittest.TestCase):
    def test_shared_pr_refused_in_any_wording(self):
        for text in ("同意 #7、#8 放進一個 PR", "同意把 #7 與 #8 併入單一 PR", "同意將兩個 issue 放在一個 PR"):
            with self.subTest(text=text):
                io = FakeIO()
                with self.assertRaises(ValueError):
                    coordinator.decide(io, "issue", 7, "approve", "依 #7", text)
                self.assertEqual(io.posted, [])

    def test_separate_prs_recorded(self):
        for text in ("同意重跑 #7 的測試，#8 另開 PR", "#7 與 #8 各開一個 PR"):
            with self.subTest(text=text):
                io = FakeIO()
                coordinator.decide(io, "issue", 7, "approve", "依 #7", text)
                self.assertEqual(len(io.posted), 1)
