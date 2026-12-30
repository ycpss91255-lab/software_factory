import unittest

import _paths  # noqa: F401
import coordinator
from test_coordinator_decide import FakeIO


class DecisionKindsTest(unittest.TestCase):
    def test_owner_kinds_cannot_exempt(self):
        for kind in ("skip", "scope_change", "merge"):
            with self.subTest(kind=kind):
                io = FakeIO()
                with self.assertRaises(ValueError):
                    coordinator.decide(io, "issue", 7, kind, "依 #7", "同意將 #7 和 #8 合成一個合集 PR", by="owner")
                self.assertEqual(io.posted, [])

    def test_rejection_is_recorded(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "reject", "依 #7", "拒絕合集 PR，每個 issue 各開一個 PR")
        self.assertEqual(len(io.posted), 1)
