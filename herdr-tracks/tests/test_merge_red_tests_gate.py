import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402
from test_red_by_tester_gates import CFG, G, green, red, snap, status  # noqa: E402

BASE_TIP = "f" * 40


def fake_merge(files=("tests/test_a.py",), parents=None):
    c = green(sha="d" * 40, subject="Merge 調整測試（#7）", files=files, body="")
    if parents is not None:
        c["parents"] = parents
    return c


class FakeMergeSubjectTest(unittest.TestCase):
    def test_single_parent_commit_with_merge_subject_touching_red_test_fails(self):
        res = pr_gates.evaluate(snap([red(), green(), fake_merge(parents=[G])]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")
        self.assertEqual(status(res, "commit_messages"), "fail")

    def test_merge_subject_without_parent_information_is_not_trusted(self):
        res = pr_gates.evaluate(snap([red(), green(), fake_merge()]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")
        self.assertEqual(status(res, "commit_messages"), "fail")

    def test_real_merge_subject_with_two_parents_passes_commit_messages(self):
        m = fake_merge(files=("src/b.py",), parents=[G, BASE_TIP])
        m["base_files"] = ["src/b.py"]
        res = pr_gates.evaluate(snap([red(), green(), m]), CFG)
        self.assertEqual(status(res, "commit_messages"), "pass")
        self.assertEqual(status(res, "builder_no_red_test_change"), "pass")


if __name__ == "__main__":
    unittest.main()
