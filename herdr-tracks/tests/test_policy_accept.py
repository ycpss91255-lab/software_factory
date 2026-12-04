"""accept.py --pr 對 builder 明確拒絕（#295）：它會對真實 PR 操作，builder 看到的要是「拒絕＋原因」，不是「未涵蓋」。
不論腳本放在哪個目錄（舊的 tools/、use/）、旗標怎麼寫（--pr=、縮寫 --p）、前面串接什麼，都不得放行。"""
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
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
    'git log --oneline --grep "docs: builder 不得執行 accept.py --pr（#295）"',   # builder 的 git commit 改經 commit_tdd.py（#303）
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
