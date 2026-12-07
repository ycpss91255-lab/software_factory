import json
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402

P1, P2, A, M = "1" * 40, "2" * 40, "a" * 40, "m" * 40


class G:
    def __init__(self):
        self.calls = []

    def gh(self, *a):
        self.calls.append(a)
        if a[:2] == ("pr", "view"):
            return json.dumps({"title": "T", "body": "B", "comments": [], "files": [],
                               "commits": [{"oid": A}, {"oid": M}]})
        if a[:2] == ("pr", "diff"):
            return ""
        if a == ("api", f"repos/o/r/commits/{A}"):
            return json.dumps({"commit": {"message": "feat(x): y（#7）"}, "parents": [{"sha": P1}],
                               "files": [{"filename": "src/a.py"}]})
        if a == ("api", f"repos/o/r/commits/{M}"):
            return json.dumps({"commit": {"message": "Merge branch 'agent' into feat/7-x"},
                               "parents": [{"sha": A}, {"sha": P2}],
                               "files": [{"filename": "tests/test_a.py"}, {"filename": "src/b.py"}]})
        if a == ("api", f"repos/o/r/compare/{A}...{P2}"):
            return json.dumps({"files": [{"filename": "src/b.py"}, {"filename": "docs/c.md"}]})
        raise AssertionError(f"unexpected gh call {a}")


class SnapshotMergeParentsTest(unittest.TestCase):
    def test_commits_carry_parents_and_merges_carry_base_side_files(self):
        g = G()
        a, m = lead_run.fetch_snapshot(g, "o/r", 3)["commits"]
        self.assertEqual(a["parents"], [P1])
        self.assertNotIn("base_files", a)
        self.assertEqual(m["parents"], [A, P2])
        self.assertEqual(m["base_files"], ["src/b.py", "docs/c.md"])


if __name__ == "__main__":
    unittest.main()
