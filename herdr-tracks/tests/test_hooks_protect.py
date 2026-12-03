import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))


class ProtectHookTests(unittest.TestCase):
    def test_admin_merge(self):
        from protect import decide

        self.assertEqual(decide("gh pr create --title '含 --admin 的說明'"), ("allow", ""))
        self.assertEqual(decide("gh pr merge 157 --merge"), ("allow", ""))
        verdict, reason = decide("GH_TOKEN=$(gh auth token --user <user>) gh pr merge 157 --admin")
        self.assertEqual(verdict, "deny")
        self.assertIn("--admin", reason)
        self.assertNotIn("<user>", reason)
