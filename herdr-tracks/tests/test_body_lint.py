import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
GATES = os.path.join(HERE, "..", "gates")
sys.path.insert(0, GATES)
import _paths  # noqa: F401
import body_lint  # noqa: E402
import seams  # noqa: E402

SEAM = "- `demo.run(x)`｜抓得到：輸入輸出對應｜抓不到：效能"


def issue(h="##", seams_text=SEAM, drop=None, extra=""):
    parts = [("任務目標", "讓 demo 支援空輸入。"), ("內容", "新增解析函式。"), ("Test seams", seams_text),
             ("驗收標準", "- [ ] 空輸入回傳空清單"), ("相關", "- 上層：#141")]
    return "\n\n".join(f"{h} {t}\n{b}" for t, b in parts if t != drop) + extra + "\n"


PR = """Closes #7

## 事件
只處理一件事。

## Commit 對照表
| 行為 | 紅 | 綠 |
|---|---|---|
| 新行為 | a1b2c3d4e5f6 | 0f9e8d7c6b5a |

## Test seams
- x｜抓得到：a｜抓不到：b

## 未涵蓋
無

## 檢查結果
隱私掃描與全部測試通過
"""


class SeamsHeadingTest(unittest.TestCase):
    def test_form_rendered_triple_hash_heading_is_accepted(self):
        out, errs = seams.parse_seams(issue("###"))
        self.assertEqual(errs, [])
        self.assertEqual(out[0]["interface"], "`demo.run(x)`")

    def test_double_hash_still_works_and_stops_at_next_heading(self):
        out, errs = seams.parse_seams(issue("##"))
        self.assertEqual((len(out), errs), (1, []))


class IssueLintTest(unittest.TestCase):
    def test_complete_issue_passes_with_either_heading_level(self):
        for h in ("##", "###"):
            for kind in ("feature", "bug", "research"):
                self.assertEqual(body_lint.check_issue(issue(h), kind), [], (h, kind))

    def test_each_missing_section_is_reported(self):
        for title in ("任務目標", "內容", "Test seams", "驗收標準", "相關"):
            errs = body_lint.check_issue(issue(drop=title))
            self.assertTrue(any(title in e for e in errs), (title, errs))

    def test_empty_or_placeholder_section_is_missing(self):
        errs = body_lint.check_issue(issue().replace("讓 demo 支援空輸入。", "_No response_"))
        self.assertTrue(any("任務目標" in e for e in errs), errs)

    def test_incomplete_seam_line_is_reported(self):
        errs = body_lint.check_issue(issue(seams_text="- demo.run(x)｜抓得到：輸入輸出對應"))
        self.assertTrue(any("seam" in e.lower() for e in errs), errs)

    def test_research_may_declare_no_seams(self):
        text = issue(seams_text="無（研究類，沒有行為變更）")
        self.assertEqual(body_lint.check_issue(text, "research"), [])
        self.assertTrue(body_lint.check_issue(text, "feature"))

    def test_acceptance_needs_a_checkbox_and_related_needs_parent(self):
        self.assertTrue(any("驗收" in e for e in body_lint.check_issue(issue().replace("- [ ] 空輸入回傳空清單", "空輸入要回傳空清單"))))
        self.assertTrue(any("上層" in e for e in body_lint.check_issue(issue().replace("- 上層：#141", "- 無"))))

    def test_privacy_is_rejected(self):
        leak = issue(extra="\n路徑 /ho" + "me/someone/x\n")
        self.assertTrue(any("個資" in e for e in body_lint.check_issue(leak)))

    def test_unknown_kind_rejected(self):
        with self.assertRaises(ValueError):
            body_lint.check_issue(issue(), "chore")


class RepairIssueTest(unittest.TestCase):
    cause = "## Root cause\n空輸入仍取首項，見 `demo.py:17`。"
    example = "## 最小範例\n```text\n$ python3 demo.py ''\nIndexError\n```"

    def lint(self, *sections, kind="bug", labels=""):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "issue.md")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write("\n\n".join([issue(), *sections]))
            result = subprocess.run(
                [sys.executable, "-I", os.path.join(GATES, "body_lint.py"), "issue", path,
                 "--kind", kind, "--labels", labels], capture_output=True, text=True)
            self.assertIn(result.returncode, (0, 1), result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            return result.returncode

    def test_repair_requires_root_cause(self):
        self.assertEqual(self.lint(self.cause, self.example), 0)
        self.assertEqual(self.lint(self.example), 1)

    def test_repair_requires_minimal_example(self):
        self.assertEqual(self.lint(self.cause), 1)

    def test_repair_requires_evidence_in_each_section(self):
        linked = "### Root cause\nhttps://example.org/reports/17"
        self.assertEqual(self.lint(linked, "#" + self.example), 0)
        for cause, example in [
            ("## Root cause\n見上面", self.example),
            (self.cause, "## 最小範例\n見上面"),
            ("### Root cause\n見上面", "#" + self.example),
            (linked, "### 最小範例\n見上面"),
        ]:
            with self.subTest(cause=cause, example=example):
                self.assertEqual(self.lint(cause, example), 1)

    def test_bug_label_requires_repair_sections_for_feature(self):
        self.assertEqual(self.lint(kind="feature", labels="priority"), 0)
        self.assertEqual(self.lint(self.cause, self.example, kind="feature", labels="priority,bug"), 0)
        self.assertEqual(self.lint(kind="feature", labels="priority,bug"), 1)

    def test_repair_rejects_any_section_without_evidence(self):
        linked = "## 最小範例\nhttps://example.org/reports/18"
        self.assertEqual(self.lint(self.cause, linked), 0)
        for body in ("空輸入時的處理邏輯有誤。", "", "_No response_"):
            for cause, example in [
                ("## Root cause\n" + body, self.example),
                (self.cause, "## 最小範例\n" + body),
            ]:
                with self.subTest(cause=cause, example=example):
                    self.assertEqual(self.lint(cause, example), 1)

    def test_repair_ignores_headings_inside_a_fence(self):
        for fence in ("```", "~~~"):
            with self.subTest(fence=fence):
                sample = f"{fence}text\n## Root cause\ndemo.py:17\n## 最小範例\ndemo.py:18\n{fence}"
                self.assertEqual(self.lint(sample), 1)

    def test_repair_accepts_command_output_containing_heading_lines(self):
        for fence in ("```", "~~~"):
            body = f"{fence}text\n$ cat issue.md\n## 內容\n修正輸入檢查\n{fence}"
            for cause, example in [
                ("## Root cause\n" + body, self.example),
                (self.cause, "## 最小範例\n" + body),
            ]:
                with self.subTest(cause=cause, example=example):
                    self.assertEqual(self.lint(cause, example), 0)

    def test_repair_rejects_fenced_prose_as_command_output(self):
        for body in ("```text\n見上面\n```", "~~~\n空輸入時的處理邏輯有誤。\n~~~"):
            for cause, example in [
                ("## Root cause\n" + body, self.example),
                (self.cause, "## 最小範例\n" + body),
            ]:
                with self.subTest(cause=cause, example=example):
                    self.assertEqual(self.lint(cause, example), 1)

    def test_repair_rejects_quantities_as_line_numbers(self):
        self.assertEqual(self.lint("## Root cause\n見 src/demo.py:17。", self.example), 0)
        for cause, example in [
            ("## Root cause\n逾時:30秒", self.example),
            (self.cause, "## 最小範例\n重試:3次"),
            ("## Root cause\nsrc/demo.py:30秒", self.example),
        ]:
            with self.subTest(cause=cause, example=example):
                self.assertEqual(self.lint(cause, example), 1)

    def test_repair_rejects_chinese_numeric_fields_as_file_references(self):
        for cause, example in [
            ("## Root cause\n重現步驟:1 開啟程式後壞掉", self.example),
            (self.cause, "## 最小範例\n退出碼:1"),
        ]:
            with self.subTest(cause=cause, example=example):
                self.assertEqual(self.lint(cause, example), 1)

    def test_repair_rejects_english_numeric_fields_as_file_references(self):
        for cause, example in [
            ("## Root cause\ntimeout:30", self.example),
            (self.cause, "## 最小範例\nexit code:1"),
        ]:
            with self.subTest(cause=cause, example=example):
                self.assertEqual(self.lint(cause, example), 1)

    def test_repair_rejects_reworded_headings_without_evidence(self):
        for heading in ("## Root Cause", "## Root cause：", "**Root cause**", "## 根本原因"):
            with self.subTest(heading=heading):
                self.assertEqual(self.lint(heading + "\n見上面", self.example), 1)
        for heading in ("## 最小範例：", "**最小範例**", "## 最小重現"):
            with self.subTest(heading=heading):
                self.assertEqual(self.lint(self.cause, heading + "\n見上面"), 1)


class PrLintTest(unittest.TestCase):
    def test_complete_pr_passes(self):
        self.assertEqual(body_lint.check_pr(PR), [])

    def test_closes_exactly_one(self):
        self.assertTrue(any("Closes" in e for e in body_lint.check_pr(PR.replace("Closes #7", "沒有"))))
        self.assertTrue(any("Closes" in e for e in body_lint.check_pr(PR + "\nCloses #8\n")))

    def test_each_section_required(self):
        for title in ("事件", "Commit 對照表", "Test seams", "未涵蓋", "檢查結果"):
            errs = body_lint.check_pr(PR.replace("## " + title, "## 其他"))
            self.assertTrue(any(title in e for e in errs), (title, errs))

    def test_table_needs_a_sha(self):
        errs = body_lint.check_pr(PR.replace("a1b2c3d4e5f6", "待補").replace("0f9e8d7c6b5a", "待補"))
        self.assertTrue(any("SHA" in e for e in errs), errs)

    def test_pasted_evidence_headings_rejected(self):
        self.assertTrue(any("證據" in e for e in body_lint.check_pr(PR + "\n## Red evidence\n輸出\n")))

    def test_privacy_is_rejected(self):
        self.assertTrue(any("個資" in e for e in body_lint.check_pr(PR + "\nssh u@" + "172." + "16.0.9\n")))


class CliTest(unittest.TestCase):
    def run_cli(self, mode, text, *extra):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        return subprocess.run([sys.executable, "-I", os.path.join(GATES, "body_lint.py"), mode, f.name, *extra],
                              capture_output=True, text=True)

    def test_ok_exit_0(self):
        self.assertEqual(self.run_cli("issue", issue()).returncode, 0)
        self.assertEqual(self.run_cli("pr", PR).returncode, 0)
        self.assertEqual(self.run_cli("issue", issue(seams_text="無（研究類）"), "--kind", "research").returncode, 0)

    def test_bad_issue_exit_1_with_example(self):
        p = self.run_cli("issue", issue(drop="內容"))
        self.assertEqual(p.returncode, 1)
        out = p.stdout + p.stderr
        self.assertIn("內容", out)
        self.assertIn("範例", out)
        self.assertIn("## Test seams", out)

    def test_bad_pr_exit_1_with_example(self):
        p = self.run_cli("pr", "Closes #7\n")
        self.assertEqual(p.returncode, 1)
        self.assertIn("## Commit 對照表", p.stdout + p.stderr)

    def test_missing_file_exit_2(self):
        p = subprocess.run([sys.executable, "-I", os.path.join(GATES, "body_lint.py"), "issue", "/nonexistent/x.md"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
