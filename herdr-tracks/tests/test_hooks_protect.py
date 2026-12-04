"""透過 decide(command) 驗證保護 hook 的判定。"""
import importlib.util
from pathlib import Path
import unittest

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"


class ProtectTests(unittest.TestCase):
    def assert_verdicts(self, expected, commands):
        self.assertTrue(HOOK.is_file(), "保護 hook 尚未提供 decide(command)")
        spec = importlib.util.spec_from_file_location("policy_guard", HOOK)
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        for command in commands:
            with self.subTest(command=command):
                verdict, reason = guard.decide(command)
                self.assertEqual(verdict, expected)
                if verdict == "deny":
                    self.assertTrue(reason)
                    self.assertNotIn("<private>", reason)

    def test_merge(self):
        self.assert_verdicts("deny", (
            'GH_TOKEN=$(gh auth token --user demo) gh pr merge 1 --admin --merge',
            '/usr/bin/gh pr merge --admin=true',
        ))
        self.assert_verdicts("allow", ('gh pr merge --merge', 'gh pr create'))
