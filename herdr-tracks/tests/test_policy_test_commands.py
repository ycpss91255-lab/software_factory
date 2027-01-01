import unittest

import _paths  # noqa: F401
import policy  # noqa: E402
import uncovered  # noqa: E402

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
    "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q; python3 -W ignore -m unittest discover -s x",
    "git status && python3 -W ignore -m unittest discover -s herdr-tracks/tests",
    "true | python3 -W ignore -m unittest discover -s herdr-tracks/tests",
    "bash -c 'python3 -W ignore -m unittest discover -s herdr-tracks/tests'",
]
NOT_ALLOWED = [
    "python3 -I -X dev -m unittest discover -s herdr-tracks/tests -p test_a.py",
    "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | frobnicate",
    "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py |& frobnicate",
    "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py 2>&1 & frobnicate",
    "echo \\>& frobnicate",
]
PIPEFAIL = [
    "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | rg '^(Ran |FAILED|OK|FAIL:|ERROR:)'",
    "set -o pipefail && python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | grep -E '^(Ran|FAILED|OK)'",
    "set -o pipefail\npython3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | rg -A 10 '^(FAIL:|ERROR:|Ran [0-9]+ tests)'",
    "set -o pipefail; PYTHONDONTWRITEBYTECODE=1 python3 -I -m unittest discover -s worktree-tools/tests -p test_a.py 2>&1 | tail -n 20",
    "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | rg x | tail -n 5",
    "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | grep -E '^(Ran|FAILED)'",
]
PIPEFAIL_BYPASS = [
    "set -o pipefail; rm -rf x",
    "set -o pipefail; echo hi",
    "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | rg x > file",
    "set -o pipefail; python3 -I -W ignore -m unittest discover -s herdr-tracks/tests -q 2>&1 | rg x",
    "set -o pipefail; PYTHONWARNINGS=ignore python3 -I -m unittest discover -s herdr-tracks/tests | rg x",
    "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q; rm -rf x",
    "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q && rm -rf x",
    "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | rg x | sh",
    "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | xargs rm",
    "set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 & rm -rf x",
    "set -o pipefail python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | rg x",
    "set -o pipefail; set -o pipefail; rm -rf x",
    "set -o pipefail; bash -c 'rm -rf x' | rg x",
]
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

    def test_full_suite_allowed_for_tester(self):
        for cmd in FULL:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "tester"), ("allow", ""))
                single = cmd.replace("/tests", "/tests -p test_a.py")
                self.assertEqual(self.d(single, "builder"), ("allow", ""))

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
        for cmd in ("python3 -I -m unittest discover -s x -p test_a.py 2>&1 & git push origin agent",
                    "python3 -I -m unittest discover -s x -p test_a.py 2>&1 && git push --force origin feat/1-x",
                    "python3 -I -m unittest discover -s x -p test_a.py |& git push origin main"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "builder")[0], "deny")

    def test_mentions_are_not_denied(self):
        for cmd in MENTIONS:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.d(cmd, "admin" if cmd.startswith("git commit") else "builder")[0], "deny")


class PipefailTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def test_pipefail_prefix_and_filters_allowed(self):
        for role in ROLES:
            for cmd in PIPEFAIL:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(policy.decide_command(self.pol, role, cmd, CTX, WT), ("allow", ""))
                    self.assertEqual(uncovered.classify(self.pol, role, cmd, CTX, WT)["verdict"], "allow")

    def test_pipefail_bypasses_rejected(self):
        for role in ROLES:
            for cmd in PIPEFAIL_BYPASS:
                with self.subTest(role=role, cmd=cmd):
                    self.assertNotEqual(policy.decide_command(self.pol, role, cmd, CTX, WT)[0], "allow")
                    self.assertNotIn(uncovered.classify(self.pol, role, cmd, CTX, WT)["verdict"], ("allow", "auto"))

    def test_pipefail_does_not_hide_warning_denial(self):
        for cmd in PIPEFAIL_BYPASS[3:5]:
            with self.subTest(cmd=cmd):
                v, why = policy.decide_command(self.pol, "builder", cmd, CTX, WT)
                self.assertEqual(v, "deny")
                self.assertIn("警告", why)


if __name__ == "__main__":
    unittest.main()
