import unittest

from test_accept_replay import DISCOVER, ReplayRepo, TEST_CALC, red_message


class BodyDiffReplayTest(unittest.TestCase):
    def test_replay_requires_a_matching_failure_from_an_applicable_source_diff(self):
        source = ("--- a/calc.py\n+++ b/calc.py\n@@ -2 +2 @@\n"
                  "-    return a + b\n+    return a - b\n")
        change_test = ("--- a/tests/test_calc.py\n+++ b/tests/test_calc.py\n@@ -8 +8 @@\n"
                       "-        self.assertEqual(calc.add(1, 2), 3)\n"
                       "+        self.assertEqual(calc.add(1, 2), 4)\n")
        create = "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+x = 1\n"
        for label, patch, failure, expected in (
            ("valid", source, "test_add", 0),
            ("still passes", source.replace("a - b", "b + a"), "test_add", 1),
            ("wrong failure", source, "test_other", 1),
            ("test edit", change_test, "test_add", 1),
            ("new file", source + create, "test_add", 1),
            ("parent", source.replace("calc.py", "sub/../calc.py"), "test_add", 1),
            ("outside", source + create.replace("new.py", "../new.py"), "test_add", 1),
            ("stale", source.replace("a + b", "a * b"), "test_add", 1),
            ("already red", source, "test_add", 0),
            ("already red mismatch", source, "test_other", 1),
        ):
            with self.subTest(case=label):
                repo = ReplayRepo(self)
                if not label.startswith("already red"):
                    repo.write("calc.py", "def add(a, b):\n    return a + b\n", repo.wt)
                    repo.commit("chore: 準備既有加法（#1）", repo.wt)
                repo.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3), repo.wt)
                message = red_message(DISCOVER, f"FAIL: {failure}")
                red = repo.commit(message + f"\n```diff\n{patch}```\n", repo.wt)
                repo.green(red, body="def add(a, b):\n    return b + a\n")
                before = repo.state()
                status, output = repo.replay()
                self.assertEqual(repo.state(), before)
                self.assertEqual(status, expected, output)
                if expected == 0:
                    self.assertIn("FAIL: test_add", output)
                    if label == "valid":
                        self.assertIn("diff", output.lower())
