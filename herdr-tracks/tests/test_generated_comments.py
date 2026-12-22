import re
import unittest
from pathlib import Path

import _paths  # noqa: F401
import coordinator
import decisions
from test_coordinator_decide import FakeIO
from test_decisions import dec


class GeneratedComments(unittest.TestCase):
    def test_decision_format_with_plain_basis(self):
        date = "2026-12-05"
        basis = "依範圍規則"
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "approve", basis, "通過", date=date)
        bodies = {
            "decide": io.posted[0][2],
            "owner": decisions.decision_comment("owner", "approve", basis, "通過", date),
            "forwarded": decisions.forwarded_comment("owner", "通過", date),
            "supervisor": decisions.format_comment(dec(), date, basis=basis),
        }
        root = Path(__file__).resolve().parents[2]
        for source, body in bodies.items():
            with self.subTest(source=source, check="conclusion"):
                self.assertTrue(body.startswith("結論："), body.splitlines()[0])
            with self.subTest(source=source, check="evidence"):
                prose = re.sub(r"^\[decision:.*?\]$", "", body, flags=re.M)
                files = re.findall(r"`([^`:\r\n]+):[1-9][0-9]*`", prose)
                if not any((root / f).resolve().is_relative_to(root) and (root / f).is_file() for f in files):
                    self.assertRegex(prose, r"(?<![\w+.-])https://[\w-]+|(?<![a-zA-Z0-9_])[a-fA-F0-9]{40}(?![a-zA-Z0-9_])")
