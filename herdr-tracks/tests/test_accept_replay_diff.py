import os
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


def diff_of(name, hunk):
    return f"--- a/{name}.py\n+++ b/{name}.py\n{hunk}"


class BodyDiffPairTest(unittest.TestCase):
    def pair(self, repo, name, patch, *, body, command=DISCOVER, extra_test="", fixed=None):
        repo.write(f"{name}.py", body, repo.wt)
        repo.commit("chore: 準備既有程式（#1）", repo.wt)
        test = TEST_CALC.format(a=1, b=2, want=3).replace("calc", name)
        repo.write(f"tests/test_{name}.py", test + extra_test, repo.wt)
        message = red_message(command.replace("test_calc.py", f"test_{name}.py"), "FAIL: test_add")
        red = repo.commit(message + (f"\n```diff\n{patch}```\n" if patch else ""), repo.wt)
        rel = f"{name}.py" if fixed else f"{name}.txt"
        return red, repo.green(red, rel=rel, body=fixed or "done\n")

    def section(self, output, pair):
        red, green = pair
        head = f"紅 {red[:12]} 綠 {green[:12]}"
        self.assertIn(head, output)
        return output.split(head, 1)[1].split("\n紅 ", 1)[0]

    def test_replay_applies_zero_context_hunks_in_the_middle_of_a_file(self):
        body = "def add(a, b):\n    total = a\n    total += b\n    return total\n"
        for label, hunk in (
            ("change", "@@ -3 +3 @@\n-    total += b\n+    total -= b\n"),
            ("delete", "@@ -3 +2,0 @@\n-    total += b\n"),
        ):
            with self.subTest(case=label):
                repo = ReplayRepo(self)
                self.pair(repo, "calc", diff_of("calc", hunk), body=body)
                before = repo.state()
                status, output = repo.replay()
                self.assertEqual(status, 0, output)
                self.assertEqual(repo.state(), before)
                self.assertEqual(os.listdir(repo.box), [])

    def test_replay_applies_git_diff_output_whose_blank_context_lost_its_space(self):
        body = ("def zero():\n    return 0\n\n\n"
                "def add(a, b):\n    total = a\n\n    total += b\n\n    return total\n")
        patch = ("diff --git a/calc.py b/calc.py\nindex 1111111..2222222 100644\n--- a/calc.py\n+++ b/calc.py\n"
                 "@@ -5,6 +5,6 @@ def zero():\n def add(a, b):\n     total = a\n \n"
                 "-    total += b\n+    total -= b\n \n     return total\n")
        repo = ReplayRepo(self)
        red, _ = self.pair(repo, "calc", patch, body=body)
        self.assertIn("total = a\n\n-", repo.git("log", "-1", "--format=%B", red))
        before = repo.state()
        status, output = repo.replay()
        self.assertEqual(status, 0, output)
        self.assertEqual(repo.state(), before)
        self.assertEqual(os.listdir(repo.box), [])

    def test_replay_rejects_only_the_pair_whose_diff_mixes_in_a_forbidden_change(self):
        body = "def add(a, b):\n    return a + b\n"
        hunk = "@@ -2 +2 @@\n-    return a + b\n+    return a - b\n"
        for label, extra in (
            ("test edit", "--- a/tests/test_mixed.py\n+++ b/tests/test_mixed.py\n@@ -8 +8 @@\n"
                          "-        self.assertEqual(mixed.add(1, 2), 3)\n"
                          "+        self.assertEqual(mixed.add(1, 2), 4)\n"),
            ("copy", "diff --git a/plain.py b/extra.py\nsimilarity index 100%\n"
                     "copy from plain.py\ncopy to extra.py\n"),
            ("rename", "diff --git a/sub/calc.py b/sub/moved.py\nsimilarity index 100%\n"
                       "rename from sub/calc.py\nrename to sub/moved.py\n"),
        ):
            with self.subTest(case=label):
                repo = ReplayRepo(self)
                valid = self.pair(repo, "plain", diff_of("plain", hunk), body=body)
                mixed = self.pair(repo, "mixed", diff_of("mixed", hunk) + extra, body=body)
                before = repo.state()
                status, output = repo.replay()
                self.assertRegex(self.section(output, valid), r"\A\S*：通過", output)
                self.assertRegex(self.section(output, mixed), r"\A\S*：不通過", output)
                self.assertEqual(status, 1, output)
                self.assertEqual(repo.state(), before)
                self.assertEqual(os.listdir(repo.box), [])

    def test_replay_marks_the_diff_pair_and_judges_original_failures_as_ordinary_reds(self):
        body = "def add(a, b):\n    return a + b\n"
        hunk = "@@ -2 +2 @@\n-    return a + b\n+    return a - b\n"
        double = "\n    def test_double(self):\n        self.assertEqual(broken.double(2), 4)\n"
        repo = ReplayRepo(self)
        valid = self.pair(repo, "applied", diff_of("applied", hunk), body=body)
        ordinary = self.pair(repo, "ordinary", "", body="def add(a, b):\n    return 0\n", fixed=body)
        broken = self.pair(repo, "broken", diff_of("broken", hunk), body=body, extra_test=double,
                           fixed=body + "\n\ndef double(a):\n    return a * 2\n")
        before = repo.state()
        status, output = repo.replay()
        self.assertRegex(self.section(output, valid), r"\A\S*：通過", output)
        self.assertIn("diff", self.section(output, valid).lower())
        self.assertRegex(self.section(output, ordinary), r"\A\S*：通過", output)
        self.assertNotIn("diff", self.section(output, ordinary).lower())
        self.assertRegex(self.section(output, broken), r"\A\S*：不通過", output)
        self.assertEqual(status, 1, output)
        self.assertEqual(repo.state(), before)
        self.assertEqual(os.listdir(repo.box), [])
