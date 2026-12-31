import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import ReplayRepo

REMOTE = ("遠端", "origin", "remote")


class OriginPreconditions(unittest.TestCase):
    def test_each_failed_origin_precondition_has_its_own_reason_and_commit(self):
        reasons = {}
        for case, terms in (
            ("same", ("相同", "等於", "一致", "沒有新提交", "空範圍", "same", "equal", "empty", "==")),
            ("missing", (*REMOTE, "不存在", "找不到", "missing", "not found")),
            ("pr_head", (*REMOTE, "不符", "不一致", "pr head", "pr_head", "pr-head", "mismatch")),
            ("dirty", ("工作樹", "工作區", "乾淨", "未提交", "dirty", "clean", "worktree")),
            ("diverged", ("祖先", "分歧", "ancestor", "diverg")),
        ):
            with self.subTest(case=case):
                repo = ReplayRepo(self)
                origin = repo.git("rev-parse", "HEAD", cwd=repo.wt)
                head = repo.red()
                extra, relevant = [], (head,)
                if case == "same":
                    origin = head
                elif case == "pr_head":
                    extra, relevant = ["--pr-head", head], (head, origin)
                elif case == "dirty":
                    repo.write("calc.py", "pass\n", repo.wt)
                elif case == "diverged":
                    repo.write("note", "other branch\n")
                    origin = repo.commit("docs: 分歧（#1）")
                    relevant = (origin,)
                if case != "missing":
                    repo.git("update-ref", "refs/remotes/origin/topic", origin)
                result = subprocess.run(
                    [sys.executable, "-I", str(Path(_paths._ROOT) / "use" / "lead_decision.py"),
                     "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", "topic",
                     "--base", "base", "--box", repo.box, *extra],
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, 1, result)
                report = json.loads(result.stdout)
                self.assertIs(report["allowed"], False)
                failed = [f"{key} {item['result']}".lower() for key, item in report["checks"].items()
                          if item["passed"] is False]
                reasons[case] = re.sub(r"[0-9a-f]{7,40}", "", "\n".join(failed))
                self.assertTrue(any(any(sha[:7] in line for sha in relevant) and any(term in line for term in terms)
                                    for line in failed), failed)
        self.assertEqual(len(set(reasons.values())), 5, reasons)
