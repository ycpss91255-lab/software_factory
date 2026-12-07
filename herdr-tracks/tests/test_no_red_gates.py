import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402

DOC_ONLY = {"sha": "c0ffee12" * 5, "subject": "docs(research): 研究結論（#7）", "body": "",
            "author_email": "8+bld-acct@users.noreply.github.com",
            "files": [{"path": "docs/research/a.md", "additions": 3, "deletions": 0}]}
CFG = {"test_writer_accounts": ["tw-acct"], "builder_account": "bld-acct"}
RED_GATES = ("commit_chain", "red_by_test_writer", "builder_no_red_test_change", "red_tests_only")


def snap(commits):
    return {"title": "t", "body": "Closes #7", "commits": commits, "comments": [],
            "files": [{"path": "docs/research/a.md", "additions": 3, "deletions": 0}]}


def status(res, name):
    return next((r["status"] for r in res if r["name"] == name), "missing")


class NoRedGateTest(unittest.TestCase):
    def test_without_red_requirement_red_gates_are_skipped(self):
        res = pr_gates.evaluate(snap([DOC_ONLY]), dict(CFG, require_red=False))
        self.assertEqual({n: status(res, n) for n in RED_GATES}, {n: "skip" for n in RED_GATES})

    def test_by_default_a_code_path_without_red_still_fails_the_chain(self):
        res = pr_gates.evaluate(snap([DOC_ONLY]), CFG)
        self.assertEqual(status(res, "commit_chain"), "fail")


if __name__ == "__main__":
    unittest.main()
