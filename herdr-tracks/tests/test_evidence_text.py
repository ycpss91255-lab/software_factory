"""證據記錄在 commit 訊息的任務文字（#226）：builder、tester、reviewer 的任務與 lead_run、JS workflow 兩條路徑一致。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import pr_gates  # noqa: E402
import test_lead_run as tlr  # noqa: E402
from test_workflow import ACCTS, HARNESS, SCRIPT, base_args, steps  # noqa: E402
from test_gates import BODY, G, GREEN_MSG, R, RED_MSG, commit, green, pr, red, result  # noqa: E402


class PythonRunnerTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.r, _, _ = tlr.make(self.tmp)

    def test_builder_records_evidence_in_commit_messages(self):
        t = self.r.build_task()
        for needle in ("commit 訊息", "Red: <紅 commit SHA>", "Green: <綠 commit SHA>", "失敗輸出摘要", "通過輸出",
                       "## 事件", "## Commit 對照表", "## 未涵蓋", "## 檢查結果", "不重貼", "建立後不得編輯", "留言"):
            self.assertIn(needle, t, needle)
        self.assertNotIn("## Red evidence", t)
        self.assertNotIn("## Green evidence", t)

    def test_fix_rounds_add_commits_and_comment_the_table(self):
        t = self.r.build_task("1. [major] 壞了")
        self.assertIn("新增 commit", t)
        self.assertIn("留言", t)

    def test_tester_checks_out_red_then_green_in_disposable_worktree(self):
        t = self.r.review_task("tester", 12)
        for needle in ("拋棄式 worktree", "紅 commit 的 SHA", "綠 commit 的 SHA", "留言"):
            self.assertIn(needle, t, needle)

    def test_tester_prompt_says_where_the_disposable_worktree_goes(self):
        t = self.r.review_task("tester", 12)
        self.assertIn(f"{self.r.ws}/worktree/7/", t)     # 與 issue 同一個資料夾，整組清理才清得到（#238）
        self.assertIn("verify", t)

    def test_reviewers_verify_chain_and_report_by_comment(self):
        for axis in ("spec", "standards"):
            t = self.r.review_task(axis, 12)
            self.assertIn("commit 訊息", t, axis)
            self.assertIn("留言", t, axis)


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class WorkflowTextTest(unittest.TestCase):
    def test_workflow_builder_and_tester_text(self):
        a = base_args(accounts=dict(ACCTS, tester="tst"))
        out = json.loads(subprocess.run(["node", HARNESS, SCRIPT, json.dumps(a)], capture_output=True, text=True).stdout)
        b = steps(out)["i7-claude-supervisor"]["task"]
        for needle in ("Red: <紅 commit SHA>", "## Commit 對照表", "建立後不得編輯"):
            self.assertIn(needle, b, needle)
        self.assertNotIn("## Red evidence", b)
        t = steps(out)["i7-claude-tester"]["task"]
        for needle in ("拋棄式 worktree", "紅 commit 的 SHA", "綠 commit 的 SHA"):
            self.assertIn(needle, t, needle)
        self.assertIn("worktree/7/", t)
        self.assertIn("verify", t)


class TableInCommentsTest(unittest.TestCase):
    """退回修正產生的新紅綠 commit 不能改描述，補充對照表放在留言。"""

    def test_new_pair_listed_in_a_comment_satisfies_the_table(self):
        r2, g2 = "1a2b3c4d" * 5, "5e6f7a8b" * 5
        more = [red(r2, "test(x): red — 退回修正的行為（#7）"), green(g2, GREEN_MSG.replace(R, r2), "fix(x): 退回修正（#7）")]
        no_comment = pr(commits=[red(), green()] + more)
        self.assertEqual(result(pr_gates.evaluate(no_comment), "commit_table")["status"], "fail")
        listed = pr(commits=[red(), green()] + more, comments=[{"body": f"補充對照：{r2} / {g2}"}])
        self.assertEqual(result(pr_gates.evaluate(listed), "commit_table")["status"], "pass")


if __name__ == "__main__":
    unittest.main()
