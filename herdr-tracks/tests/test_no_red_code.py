import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402

NO_RED = {"require_red": False}


def snap(*paths):
    files = [{"path": p, "additions": 1, "deletions": 0} for p in paths]
    commit = {"sha": "d0c5e11a" * 5, "subject": "docs(research): 研究結論（#7）", "body": "", "files": files}
    return {"title": "t", "body": "Closes #7", "commits": [commit], "comments": [], "files": files}


def chain(pr):
    return next(r for r in pr_gates.evaluate(pr, NO_RED) if r["name"] == "commit_chain")


class NoRedCodeTest(unittest.TestCase):
    def test_no_red_pr_touching_only_docs_passes(self):
        res = chain(snap("docs/research/a.md", ".agents/skills/x/references/b.md"))
        self.assertNotEqual(res["status"], "fail")

    def test_research_pr_with_python_change_fails(self):
        res = chain(snap("docs/research/a.md", "herdr-tracks/use/lead_run.py"))
        self.assertEqual(res["status"], "fail")
        self.assertIn("herdr-tracks/use/lead_run.py", res["detail"])
        self.assertIn("請拆出行為 issue", res["detail"])

    def test_no_behavior_pr_with_shell_change_fails(self):
        res = chain(snap("README.md", "worktree-tools/wt.sh"))
        self.assertEqual(res["status"], "fail")
        self.assertIn("worktree-tools/wt.sh", res["detail"])

    def test_test_files_are_not_program_changes(self):
        res = chain(snap("docs/research/a.md", "herdr-tracks/tests/test_a.py"))
        self.assertNotEqual(res["status"], "fail")


if __name__ == "__main__":
    unittest.main()
