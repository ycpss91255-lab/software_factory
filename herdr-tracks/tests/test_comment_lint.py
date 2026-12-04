"""留言簡潔、不冗餘、唯一存放處的檢查（#123）。全部用假文字，不連 GitHub。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import comment_lint  # noqa: E402

GOOD = """完成 #7 的實作。

- 做了什麼：新增解析函式，處理空輸入
- 決定：空輸入回傳空清單而非丟錯，理由是呼叫端已先檢查
- 證據：見 commit 訊息的紅綠證據與 PR 描述的對照表
- 未涵蓋：多執行緒情境
- 下一步：交給 reviewer
"""


def find(res, name):
    return next(r for r in res if r["name"] == name)


class LintTest(unittest.TestCase):
    def test_good_comment_has_no_failures_or_warnings(self):
        res = comment_lint.lint(GOOD)
        self.assertEqual([r for r in res if r["status"] in ("fail", "warn")], [])

    def test_too_many_lines_warns_and_can_override(self):
        text = "\n".join(f"第 {i} 點的獨立說明內容" for i in range(80))
        self.assertEqual(find(comment_lint.lint(text), "max_lines")["status"], "warn")
        self.assertEqual(find(comment_lint.lint(text, cfg={"max_comment_lines": 200}), "max_lines")["status"], "pass")

    def test_filler_phrases_warn(self):
        text = GOOD + "\n感謝大家的辛苦，希望對你有幫助。\n"
        self.assertEqual(find(comment_lint.lint(text), "filler")["status"], "warn")

    def test_filler_list_is_configurable(self):
        text = GOOD + "\n順帶一提\n"
        self.assertEqual(find(comment_lint.lint(text), "filler")["status"], "pass")
        res = comment_lint.lint(text, cfg={"filler_phrases": ["順帶一提"]})
        self.assertEqual(find(res, "filler")["status"], "warn")

    def test_long_code_block_warns(self):
        log = "```\n" + "\n".join(f"log line {i}" for i in range(80)) + "\n```"
        res = comment_lint.lint(GOOD + log)
        self.assertEqual(find(res, "long_code_block")["status"], "warn")
        short = "```\nok\n```"
        self.assertEqual(find(comment_lint.lint(GOOD + short), "long_code_block")["status"], "pass")

    def test_duplicate_of_pr_body_warns(self):
        pr_body = "\n".join(f"這是 PR 描述中第 {i} 條完整的說明內容文字" for i in range(10))
        res = comment_lint.lint(pr_body, refs={"pr_body": pr_body})
        self.assertEqual(find(res, "duplicate")["status"], "warn")

    def test_restating_issue_body_warns(self):
        issue = "\n".join(f"issue 本文第 {i} 項需求說明已經寫得很完整" for i in range(8))
        res = comment_lint.lint(issue + "\n" + GOOD, refs={"issue_body": issue})
        self.assertEqual(find(res, "duplicate")["status"], "warn")

    def test_not_duplicate_when_content_differs(self):
        res = comment_lint.lint(GOOD, refs={"pr_body": "完全不同的內容\n另一行不同的內容文字很長很長很長"})
        self.assertEqual(find(res, "duplicate")["status"], "pass")

    def test_previous_comments_are_checked(self):
        prev = "\n".join(f"前一則留言的第 {i} 行完整敘述內容" for i in range(10))
        res = comment_lint.lint(prev, refs={"previous_comments": [prev]})
        self.assertEqual(find(res, "duplicate")["status"], "warn")

    def test_evidence_in_comment_is_allowed_as_supplementary_verification(self):
        res = comment_lint.lint(GOOD + "\n## Red evidence\n輸出\n")
        self.assertNotIn("storage", [r["name"] for r in res])
        self.assertEqual([r for r in res if r["status"] in ("fail", "warn")], [])

    def test_privacy_is_a_gate(self):
        res = comment_lint.lint(GOOD + "\nssh u@" + "172." + "16.0.9\n")
        self.assertEqual(find(res, "privacy_clean")["status"], "fail")
        self.assertEqual(find(res, "privacy_clean")["level"], "gate")

    def test_ai_signature_is_a_gate(self):
        for sig in ("Assisted-by: some-tool", "Co-Authored-By: someone <x@users.noreply.github.com>",
                    "Generated with a tool"):
            res = comment_lint.lint(GOOD + "\n" + sig + "\n")
            self.assertEqual(find(res, "ai_signature")["status"], "fail", sig)

    def test_exit_code_only_for_gates(self):
        warn_only = comment_lint.lint("感謝，希望對你有幫助。\n" + GOOD)
        self.assertEqual(comment_lint.exit_code(warn_only), 0)
        bad = comment_lint.lint(GOOD + "\nAssisted-by: x\n")
        self.assertEqual(comment_lint.exit_code(bad), 1)

    def test_thresholds_marked_uncalibrated(self):
        self.assertIn("待校準", comment_lint.DEFAULTS_NOTE)


class CliTest(unittest.TestCase):
    def test_cli_with_refs_and_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "c.md")
            p = os.path.join(d, "pr.md")
            open(c, "w", encoding="utf-8").write(GOOD)
            open(p, "w", encoding="utf-8").write("無關的內容\n")
            self.assertEqual(comment_lint.main([c, "--pr", p]), 0)
            open(c, "w", encoding="utf-8").write(GOOD + "\nAssisted-by: x\n")
            self.assertEqual(comment_lint.main([c]), 1)


if __name__ == "__main__":
    unittest.main()
