import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

WT = "/w/demo_ws/worktree/1/x"
CTX = {"worktree": WT, "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
DENIED = [
    "python3 -I herdr-tracks/use/accept.py --pr 12",
    "python3 -I herdr-tracks/tools/accept.py --pr 12",
    "python3 herdr-tracks/use/accept.py --pr=12",
    "python3 -I herdr-tracks/use/accept.py --p 12",
    "python3 -I /s/skill/herdr-tracks/use/accept.py --issue 3 --pr 12 --json",
    "python3 accept.py --pr 12",
    "PYTHONDONTWRITEBYTECODE=1 python3 -I herdr-tracks/use/accept.py --pr 12",
    "env X=1 python3 -I herdr-tracks/use/accept.py --pr 12",
    "./herdr-tracks/use/accept.py --pr 12",
    "git status && python3 -I herdr-tracks/use/accept.py --pr 12",
    "git status; python3 -I herdr-tracks/use/accept.py --pr 12",
    "true | python3 -I herdr-tracks/use/accept.py --pr 12",
    "bash -c 'python3 -I herdr-tracks/use/accept.py --pr 12'",
]
MENTIONS = [
    'git log --oneline --grep "docs: builder 不得執行 accept.py --pr（#295）"',
    "grep -n 'accept.py --pr' herdr-tracks/policy.default.toml",
]


class AcceptPrTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return policy.decide_command(self.pol, role, cmd, CTX, WT)

    def test_builder_accept_pr_denied_with_reason(self):
        for cmd in DENIED:
            with self.subTest(cmd=cmd):
                v, why = self.d(cmd)
                self.assertEqual(v, "deny")
                self.assertIn("accept.py", why)
                self.assertIn("真實 PR", why)
                self.assertIn("policy.default.toml", why)

    def test_mentions_not_denied(self):
        for cmd in MENTIONS:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.d(cmd)[0], "deny")


if __name__ == "__main__":
    unittest.main()
