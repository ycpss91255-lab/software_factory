import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))

from protect import decide


class ProtectHookTests(unittest.TestCase):
    def test_admin_merge(self):
        self.assertEqual(decide("gh pr create --title '含 --admin 的說明'"), ("allow", ""))
        self.assertEqual(decide("gh pr merge 157 --merge"), ("allow", ""))
        self.assertEqual(
            decide("GH_TOKEN=$(gh auth token --user example) gh -R org/repo pr merge 157 --admin"),
            ("deny", "禁止使用 --admin 合併"),
        )
