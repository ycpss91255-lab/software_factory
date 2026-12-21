import tempfile
import unittest

import _paths  # noqa: F401
import coordinator
from test_coordinator_decide import FakeIO


class EvidenceTest(unittest.TestCase):
    def test_decide_requires_locatable_basis(self):
        for basis in ("#59", "rules.md:12", "https://github.com/o/r/issues/59"):
            io = FakeIO()
            coordinator.decide(io, "issue", 7, "approve", basis, "通過")
            self.assertEqual(len(io.posted), 1)
        for basis in ("", "見上面", "依 rules.md", "未驗證 #59"):
            io = FakeIO()
            with self.assertRaises(ValueError, msg=basis):
                coordinator.decide(io, "issue", 7, "approve", basis, "通過")
            self.assertEqual(io.posted, [])
