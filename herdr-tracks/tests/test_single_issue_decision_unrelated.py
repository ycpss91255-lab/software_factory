import unittest

import _paths  # noqa: F401
import coordinator
from test_coordinator_decide import FakeIO


class DecisionUnrelatedTest(unittest.TestCase):
    def test_unrelated_decisions_recorded(self):
        for kind, by, text in (("skip", "owner", "略過 flaky 測試，後續另開 issue 處理"),
                               ("approve", "coordinator", "#7 與 #8 共用同一個測試環境，各開一個 PR")):
            with self.subTest(text=text):
                io = FakeIO()
                try:
                    coordinator.decide(io, "issue", 7, kind, "使用者在 #7 同意", text, by=by)
                except ValueError as error:
                    self.fail(str(error))
                self.assertEqual(len(io.posted), 1)
