"""全套測試指令的政策判定（#295）：builder／tester 跑完整測試（含 -q、2>&1 | tail）放行；
以 -W、PYTHONWARNINGS、pytest 的 --disable-warnings／-p no:warnings 隱藏警告的變體明確拒絕（不是未涵蓋）；
2>&1 等重新導向不得被當成串接符號切段，但真正的 & 背景串接仍逐段判斷。"""
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import policy  # noqa: E402

WT = "/w/demo_ws/worktree/1/x"
CTX = {"worktree": WT, "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
ROLES = ("builder", "tester")

FULL = [
    "python3 -I -m unittest discover -s herdr-tracks/tests",
    "python3 -I -m unittest discover -s herdr-tracks/tests -q",
    "python3 -I -m unittest discover -s worktree-tools/tests -q",
    "PYTHONDONTWRITEBYTECODE=1 python3 -I -m unittest discover -s herdr-tracks/tests -q",
    "python3 -I -m unittest discover -s herdr-tracks/tests -q 2>&1 | tail -5",
    "python3 -I -m unittest discover -s worktree-tools/tests 2>&1 | tail -n 20",
    f"cd {WT} && python3 -I -m unittest discover -s herdr-tracks/tests -q 2>&1 | tail -5",
    "python3 -I -m unittest discover -s herdr-tracks/tests -q &> /w/demo_ws/.box/t.log",
]
# 隱藏警告的變體：一律 deny（approvals.py 送 esc，不上報）
HIDE_WARNINGS = [
    "python3 -I -W ignore::ResourceWarning -m unittest discover -s herdr-tracks/tests -q",
    "python3 -W ignore::DeprecationWarning -I -m unittest discover -s worktree-tools/tests",
    "python3 -I -Wignore::ResourceWarning -m unittest discover -s herdr-tracks/tests",
    "python3 -IWignore -m unittest discover -s herdr-tracks/tests",
    "python3 -IW ignore -m unittest discover -s herdr-tracks/tests",
    "/usr/bin/python3 -W ignore -m unittest discover -s herdr-tracks/tests",
    "PYTHONDONTWRITEBYTECODE=1 python3 -I -W ignore -m unittest discover -s herdr-tracks/tests -q",
    "PYTHONWARNINGS=ignore python3 -I -m unittest discover -s herdr-tracks/tests",
    "PYTHONWARNINGS=ignore python3 -m unittest discover -s herdr-tracks/tests",
    "env PYTHONWARNINGS=ignore python3 -m unittest discover -s herdr-tracks/tests",
    "X=1 PYTHONWARNINGS=ignore::ResourceWarning python3 -m unittest discover -s herdr-tracks/tests",
    "python3 -I -m pytest -W ignore::DeprecationWarning herdr-tracks/tests",
    "python3 -m pytest -p no:warnings herdr-tracks/tests",
    "pytest --disable-warnings herdr-tracks/tests",
    "pytest -qW ignore herdr-tracks/tests",
    "pytest -o filterwarnings=ignore herdr-tracks/tests",
    # 串接：任一段隱藏警告就整體拒絕
    "python3 -I -m unittest discover -s herdr-tracks/tests -q; python3 -W ignore -m unittest discover -s x",
    "git status && python3 -W ignore -m unittest discover -s herdr-tracks/tests",
    "true | python3 -W ignore -m unittest discover -s herdr-tracks/tests",
    "bash -c 'python3 -W ignore -m unittest discover -s herdr-tracks/tests'",
]
# 多餘旗標：不在放行範圍（未涵蓋或拒絕都可，不得放行）
NOT_ALLOWED = [
    "python3 -I -X dev -m unittest discover -s herdr-tracks/tests",
    "python3 -I -m unittest discover -s herdr-tracks/tests -q 2>&1 | frobnicate",
    "python3 -I -m unittest discover -s herdr-tracks/tests |& frobnicate",
    "python3 -I -m unittest discover -s herdr-tracks/tests 2>&1 & frobnicate",
    "echo \\>& frobnicate",
]
# 不得誤擋：只是提到這些字
MENTIONS = [
    'git commit -m "docs: -W ignore 與 PYTHONWARNINGS 變體被拒（#295）"',
    "grep -n 'PYTHONWARNINGS' herdr-tracks/policy.default.toml",
    "grep -rn -- '-W ignore' herdr-tracks/skills",
    "diff -W 120 a.txt b.txt",
]


class FullSuiteTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role):
        return policy.decide_command(self.pol, role, cmd, CTX, WT)

    def test_full_suite_allowed_for_builder_and_tester(self):
        for role in ROLES:
            for cmd in FULL:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role), ("allow", ""))

    def test_warning_hiding_variants_denied_with_reason(self):
        for role in ROLES + ("lead", "reviewer"):
            for cmd in HIDE_WARNINGS:
                with self.subTest(role=role, cmd=cmd):
                    v, why = self.d(cmd, role)
                    self.assertEqual(v, "deny")
                    self.assertIn("警告", why)
                    self.assertIn("python3 -I -m unittest discover -s", why)

    def test_extra_flags_and_chaining_not_allowed(self):
        for role in ROLES:
            for cmd in NOT_ALLOWED:
                with self.subTest(role=role, cmd=cmd):
                    self.assertNotEqual(self.d(cmd, role)[0], "allow")

    def test_redirect_does_not_hide_a_denied_segment(self):
        for cmd in ("python3 -I -m unittest discover -s x 2>&1 & git push origin agent",
                    "python3 -I -m unittest discover -s x 2>&1 && git push --force origin feat/1-x",
                    "python3 -I -m unittest discover -s x |& git push origin main"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "builder")[0], "deny")

    def test_mentions_are_not_denied(self):
        for cmd in MENTIONS:
            with self.subTest(cmd=cmd):   # builder 的 commit 改經 commit_tdd.py（#303）：訊息內文以 lead 確認
                self.assertNotEqual(self.d(cmd, "lead" if cmd.startswith("git commit") else "builder")[0], "deny")


if __name__ == "__main__":
    unittest.main()
