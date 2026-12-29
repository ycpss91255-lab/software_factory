import json
from _snapshot_gh import snapshot_reply
import os
import sys
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402
from test_red_by_tester_gates import CFG, green, red, snap, status  # noqa: E402

MSG = "test(x): red — 新行為（#7）\n\n指令：\n  t\n"


class G:
    def gh(self, *a):
        if a[:2] in (("pr", "view"), ("api", "graphql")):
            return snapshot_reply(a, {"title": "T", "body": "B", "comments": [], "files": [],
                               "commits": [{"oid": "abc", "messageHeadline": "x", "messageBody": ""}]})
        if a[:2] == ("pr", "diff"):
            return ""
        return json.dumps({"commit": {"message": MSG},
                           "files": [{"filename": "tests/a.py", "previous_filename": "src/a.py", "status": "renamed",
                                      "additions": 0, "deletions": 0},
                                     {"filename": "tests/test_b.py", "status": "added", "additions": 1, "deletions": 0}]})


class RedRenameGateTest(unittest.TestCase):
    def test_red_commit_renaming_an_implementation_file_into_tests_fails(self):
        r = red(files=("tests/a.py",))
        r["files"][0]["previous_filename"] = "src/a.py"
        res = pr_gates.evaluate(snap([r, green()]), CFG)
        self.assertEqual(status(res, "red_tests_only"), "fail")
        detail = next(x["detail"] for x in res if x["name"] == "red_tests_only")
        self.assertIn("src/a.py", detail)

    def test_red_commit_renaming_between_test_files_passes(self):
        r = red(files=("tests/test_b.py",))
        r["files"][0]["previous_filename"] = "tests/test_a.py"
        res = pr_gates.evaluate(snap([r, green()]), CFG)
        self.assertEqual(status(res, "red_tests_only"), "pass")

    def test_builder_commit_renaming_a_red_test_file_away_fails(self):
        g = green(files=("tests/test_moved.py",))
        g["files"][0]["previous_filename"] = "tests/test_a.py"
        res = pr_gates.evaluate(snap([red(), g]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")
        detail = next(x["detail"] for x in res if x["name"] == "builder_no_red_test_change")
        self.assertIn("tests/test_a.py", detail)

    def test_snapshot_keeps_previous_filename_of_renamed_files(self):
        files = lead_run.fetch_snapshot(G(), "o/r", 3)["commits"][0]["files"]
        self.assertEqual(files[0]["path"], "tests/a.py")
        self.assertEqual(files[0].get("previous_filename"), "src/a.py")
        self.assertNotIn("previous_filename", files[1])


if __name__ == "__main__":
    unittest.main()
