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
PRODUCT_SEAM = "- 介面：use/lead_run.py｜抓得到：輸入輸出對應｜抓不到：效能"
APPROVAL_LINK = "https://github.com/ycpss91255-lab/software_factory/issues/691#issuecomment-7879291655"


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
                self.assertEqual(body_lint.check_issue(issue(h, PRODUCT_SEAM), kind), [], (h, kind))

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
                stream.write("\n\n".join([issue(seams_text=PRODUCT_SEAM), *sections]))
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
        self.assertEqual(self.run_cli("issue", issue(seams_text=PRODUCT_SEAM)).returncode, 0)
        self.assertEqual(self.run_cli("pr", PR).returncode, 0)
        self.assertEqual(self.run_cli("issue", issue(seams_text="無（研究類）"), "--kind", "research").returncode, 0)

    def test_issue_rejects_only_seam_without_interface_field(self):
        p = self.run_cli("issue", issue(seams_text=PRODUCT_SEAM.replace("介面：", "")))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("介面", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_form_rejects_missing_interface_in_middle_seam(self):
        middle = "- demo.py｜抓得到：解析結果｜抓不到：效能"
        last = "- 介面：lead.md｜抓得到：內容｜抓不到：執行結果"
        body = issue("###", f"{PRODUCT_SEAM}\n{middle}\n{last}")
        p = self.run_cli("issue", body)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("介面", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_approval_requires_a_concrete_request(self):
        change = "修改 test_scan.py 的逾時設定。\n使用者核准："
        for record in ("尚未核准", "待核准"):
            with self.subTest(record=record):
                p = self.run_cli("issue", issue().replace("新增解析函式。", change + record))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("核准", (p.stdout + p.stderr).partition("範例")[0])
        approved = change + APPROVAL_LINK
        p = self.run_cli("issue", issue(seams_text=PRODUCT_SEAM).replace("新增解析函式。", approved))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_issue_seam_requires_product_interface(self):
        suffix = "｜抓得到：敘述中的指令參數仍用 repo 相對路徑｜抓不到：純描述原始碼位置的文字（應允許）"
        for interface in ("`test_skill_command_paths.py` 的掃描輸入", "TEST_SCAN.PY",
                          "`herdr-tracks/tests/helpers.py`", "worktree-tools/TeStS/helpers.py",
                          "pkg/tests/nested/scan.py"):
            with self.subTest(interface=interface):
                p = self.run_cli("issue", issue(seams_text=f"- {interface}{suffix}"))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("產品", (p.stdout + p.stderr).partition("範例")[0])
        product = "- 介面：`lead.md` 的內容｜抓得到：`test_skill_command_paths.py` 掃描的參數｜抓不到：效能"
        p = self.run_cli("issue", issue(seams_text=product))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_issue_unicode_test_paths(self):
        seam = SEAM.replace("`demo.run(x)`", "test_掃描.py")
        change = "修改 tests/掃描/helpers.py 的逾時設定。"
        for body, hint in ((issue(seams_text=seam), "產品"), (issue().replace("新增解析函式。", change), "核准")):
            with self.subTest(hint=hint):
                p = self.run_cli("issue", body)
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn(hint, (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_test_only_changes_require_user_approval(self):
        original = (
            "- 盤點（2026-12-17，`60ba569`）：`herdr-tracks/tests` 直接呼叫 `subprocess.run`／"
            "`check_output`／`check_call` 134 處，其中 106 處、57 個檔案沒有 `timeout`。"
            "例如 `test_wtlayout.py` 對暫存 bare repo 的 `git push`。\n"
            "- 改經由同一個有逾時的 helper，逾時時結束整個 session 並指出指令"
            "（做法可沿用 #669 的 `worktree-tools/tests/helpers.py`）。\n"
            "- 斷言不變，不刪既有測試。"
        )
        table = "| 修改檔案 | 工作 |\n|---|---|\n| `pkg/Tests/unit/helpers.py` | 加上逾時 |"
        for content in (original, table, "修改 test_wtlayout.py，尚未取得使用者核准。"):
            with self.subTest(content=content):
                p = self.run_cli("issue", issue().replace("新增解析函式。", content))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertRegex((p.stdout + p.stderr).partition("範例")[0], "核准|同意|明確要求")
        for content in (original + "\n使用者核准：" + APPROVAL_LINK,
                        table + "\n| `pkg/run.py` | 加上逾時 |"):
            with self.subTest(content=content):
                p = self.run_cli("issue", issue(seams_text=PRODUCT_SEAM).replace("新增解析函式。", content))
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_issue_markdown_and_punctuation_around_test_paths(self):
        for path in ("**test_scan.py**", "**tests/**", "_test_scan.py_", "test_scan.py.", "test_*.py"):
            with self.subTest(path=path, section="Test seams"):
                p = self.run_cli("issue", issue(seams_text=SEAM.replace("`demo.run(x)`", path)))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("產品", (p.stdout + p.stderr).partition("範例")[0])
            with self.subTest(path=path, section="內容"):
                p = self.run_cli("issue", issue().replace("新增解析函式。", f"修改 {path}"))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("核准", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_seam_rejects_test_directory_and_any_test_line(self):
        suffix = "｜抓得到：掃描結果｜抓不到：效能"
        product = "\n".join(f"- 介面：{i}{suffix}" for i in (
            "`use/latest_run.py` 的結束碼", "`contests/rank.py` 的結束碼",
            "`shared/attest_rules.py` 的訊息", "`config.example.toml` 的 `[roles] test_writers` 設定值"))
        p = self.run_cli("issue", issue(seams_text=product))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for h, seams_text in (("##", f"- `herdr-tracks/tests/` 的掃描輸入{suffix}"),
                              ("###", f"- worktree-tools/Tests/ 的掃描輸入{suffix}"),
                              ("##", f"{SEAM}\n- `test_scan.py` 的掃描輸入{suffix}"),
                              ("###", f"- `pkg/tests/scan.py` 的掃描輸入{suffix}\n{SEAM}")):
            with self.subTest(seams_text=seams_text):
                p = self.run_cli("issue", issue(h, seams_text=seams_text))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("產品", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_interface_rejects_test_directory_and_runner_commands(self):
        for target in ("tests", "discover -s tests", "pytest tests -q",
                       "unittest tests.test_body_lint", "unittest test_body_lint"):
            with self.subTest(target=target):
                seam = f"- 介面：{target}｜抓得到：輸出｜抓不到：效能"
                p = self.run_cli("issue", issue(seams_text=seam))
                output = p.stdout + p.stderr
                self.assertEqual(p.returncode, 1, output)
                self.assertRegex(output.partition("範例")[0], r"產品.*介面")

    def test_issue_interface_test_targets_are_rejected_beyond_reported_samples(self):
        for target in ("`tests`", "Tests", "python3 -I -m unittest test_seams", "pytest -q tests"):
            with self.subTest(target=target):
                seam = f"- 介面：{target}｜抓得到：輸出｜抓不到：效能"
                p = self.run_cli("issue", issue(seams_text=seam))
                output = p.stdout + p.stderr
                self.assertEqual(p.returncode, 1, output)
                self.assertRegex(output.partition("範例")[0], r"產品.*介面")

    def test_issue_interface_rejects_test_substrings_in_arguments_and_paths(self):
        for target in ("discover --start-directory=tests", "discover -stests",
                       "unittest discover --start-directory=tests", "unittest discover -stests"):
            with self.subTest(target=target):
                seam = f"- 介面：{target}｜抓得到：輸出｜抓不到：效能"
                p = self.run_cli("issue", issue(seams_text=seam))
                output = p.stdout + p.stderr
                self.assertEqual(p.returncode, 1, output)
                self.assertRegex(output.partition("範例")[0], r"產品.*介面")

    def test_issue_tests_in_prose_is_not_a_directory(self):
        seam = "- 介面：demo.py 回報的 tests 數量｜抓得到：輸入輸出對應｜抓不到：效能"
        for body in (issue(seams_text=seam),
                     issue(seams_text=PRODUCT_SEAM).replace("新增解析函式。", "新增解析函式，完成後 tests 全過。")):
            with self.subTest(body=body):
                p = self.run_cli("issue", body)
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_issue_test_directory_only_changes_require_user_approval(self):
        for content in ("修改 `use/latest_run.py` 的逾時處理。", "修改 `contests/rank.py` 的排序。"):
            with self.subTest(content=content):
                p = self.run_cli("issue", issue(seams_text=PRODUCT_SEAM).replace("新增解析函式。", content))
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for h, content in (("##", "擴充 `herdr-tracks/tests/` 的掃描邏輯。"),
                           ("###", "加強 worktree-tools/Tests/ 的逾時處理。")):
            with self.subTest(content=content):
                p = self.run_cli("issue", issue(h).replace("新增解析函式。", content))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertRegex((p.stdout + p.stderr).partition("範例")[0], "核准|同意|明確要求")

    def test_issue_mixed_changes_with_extensionless_product_paths(self):
        for path in ("herdr-tracks/gates", ".github/CODEOWNERS", "docker/Dockerfile"):
            with self.subTest(path=path):
                content = f"修改 `{path}` 與 `test_scan.py` 的逾時處理。"
                p = self.run_cli("issue", issue(seams_text=PRODUCT_SEAM).replace("新增解析函式。", content))
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_issue_approval_not_yet_obtained_is_not_a_record(self):
        change = "修改 test_scan.py 的逾時設定。\n使用者核准："
        p = self.run_cli("issue", issue().replace("新增解析函式。", change + "尚未取得"))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("核准", (p.stdout + p.stderr).partition("範例")[0])
        approved = issue(seams_text=PRODUCT_SEAM).replace("新增解析函式。", change + APPROVAL_LINK)
        p = self.run_cli("issue", approved)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = self.run_cli("issue", approved.replace("use/lead_run.py", "`test_scan.py`"))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("產品", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_each_seam_requires_a_product_interface_field(self):
        first = "- 介面：use/lead_run.py｜抓得到：test_scan.py｜抓不到：tests/helpers.py"
        suffix = "｜抓得到：輸出｜抓不到：效能"
        for field, hint in (("lead.md", "介面"), ("介面：", "介面"),
                            ("介面：test_scan.py", "產品"), ("介面：tests/helpers.py", "產品")):
            with self.subTest(field=field):
                p = self.run_cli("issue", issue(seams_text=f"{first}\n- {field}{suffix}"))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn(hint, (p.stdout + p.stderr).partition("範例")[0])
        valid = f"{first}\n- 介面：python3 gates/body_lint.py issue demo.md{suffix}"
        p = self.run_cli("issue", issue(seams_text=valid))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_issue_approval_rejects_nonnumeric_comment_id(self):
        link = APPROVAL_LINK.rsplit("-", 1)[0] + "-abc"
        content = f"修改 test_scan.py 的逾時設定。\n使用者核准：{link}"
        p = self.run_cli("issue", issue(seams_text=PRODUCT_SEAM).replace("新增解析函式。", content))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("核准", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_approval_rejects_comment_id_with_trailing_letters(self):
        content = f"修改 test_scan.py 的逾時設定。\n使用者核准：{APPROVAL_LINK}abc"
        p = self.run_cli("issue", issue(seams_text=PRODUCT_SEAM).replace("新增解析函式。", content))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("核准", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_approval_ignores_comment_link_outside_the_record(self):
        content = "修改 test_scan.py 的逾時設定。\n使用者核准：要求將該測試的逾時上限改為 30 秒。"
        body = issue(seams_text=PRODUCT_SEAM, extra=f"\n- 參考：{APPROVAL_LINK}")
        p = self.run_cli("issue", body.replace("新增解析函式。", content))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("核准", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_test_only_approval_requires_comment_link(self):
        seam = "- 介面：use/lead_run.py｜抓得到：輸出｜抓不到：效能"
        body = issue(seams_text=seam).replace("新增解析函式。", "修改 test_scan.py 的逾時設定。\n使用者核准：")
        url = "https://github.com/ycpss91255-lab/software_factory/issues/691"
        for record in (url, url + "#issuecomment-"):
            with self.subTest(record=record):
                p = self.run_cli("issue", body.replace("使用者核准：", f"使用者核准：{record}"))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("核准", (p.stdout + p.stderr).partition("範例")[0])
        approved = body.replace("使用者核准：", f"使用者核准：{url}#issuecomment-123456789")
        p = self.run_cli("issue", approved)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_issue_fixed_format_approval_rejects_plain_text(self):
        seam = "- 介面：use/lead_run.py｜抓得到：輸出｜抓不到：效能"
        content = "修改 test_scan.py 的逾時設定。\n使用者核准：要求將該測試的逾時上限改為 30 秒。"
        p = self.run_cli("issue", issue(seams_text=seam).replace("新增解析函式。", content))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("核准", (p.stdout + p.stderr).partition("範例")[0])

    def test_issue_interface_field_is_required_before_and_after_fielded_seams(self):
        suffix = "｜抓得到：輸出｜抓不到：效能"
        fielded = f"- 介面：use/lead_run.py{suffix}"
        for seams_text, hint in ((f"- lead.md{suffix}\n{fielded}", "介面"),
                                 (f"{fielded}\n- 介面：python3 -I herdr-tracks/tests/test_body_lint.py{suffix}", "產品")):
            with self.subTest(seams_text=seams_text):
                p = self.run_cli("issue", issue(seams_text=seams_text))
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn(hint, (p.stdout + p.stderr).partition("範例")[0])

    def test_bad_issue_exit_1_with_example(self):
        p = self.run_cli("issue", issue(drop="內容"))
        self.assertEqual(p.returncode, 1)
        out = p.stdout + p.stderr
        self.assertIn("內容", out)
        self.assertIn("範例", out)
        self.assertIn("## Test seams", out)

    def test_bad_issue_example_seams_use_interface_field(self):
        p = self.run_cli("issue", issue(drop="內容"))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        shown, errs = seams.parse_seams(p.stdout.partition("範例")[2])
        self.assertEqual(errs, [])
        self.assertTrue(shown, p.stdout)
        for item in shown:
            self.assertRegex(item["interface"], r"^介面：\s*\S")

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
