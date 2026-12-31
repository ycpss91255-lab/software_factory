import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import ReplayRepo


class StrengthenPreconditions(unittest.TestCase):
    def test_failed_precondition_names_reason_and_commit(self):
        for case, terms in (
            ("branch", ("分支", "branch")),
            ("dirty", ("工作樹", "工作區", "乾淨", "未提交", "dirty", "clean", "worktree")),
            ("same", ("相同", "等於", "一致", "沒有新提交", "空範圍", "same", "equal", "empty", "==")),
            ("diverged", ("祖先", "分歧", "ancestor", "diverg")),
        ):
            with self.subTest(case=case):
                repo = ReplayRepo(self)
                prior = repo.git("rev-parse", "HEAD", cwd=repo.wt)
                head = repo.red()
                branch = "topic"
                if case == "branch":
                    branch = "other"
                elif case == "dirty":
                    repo.write("calc.py", "pass\n", repo.wt)
                elif case == "same":
                    prior = head
                else:
                    repo.write("note", "other branch\n")
                    prior = repo.commit("docs: 分歧（#1）")
                result = subprocess.run(
                    [sys.executable, "-I", str(Path(_paths._ROOT) / "use" / "lead_decision.py"),
                     "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", branch,
                     "--base", "base", "--box", repo.box, "--prior", prior],
                    capture_output=True, text=True)
                report = json.loads(result.stdout)
                self.assertIs(report["allowed"], False)
                failed = [f"{key} {item['result']}".lower() for key, item in report["checks"].items()
                          if item["passed"] is False]
                relevant = prior if case == "diverged" else head
                self.assertTrue(any(relevant[:7] in line and any(term in line for term in terms)
                                    for line in failed), failed)
