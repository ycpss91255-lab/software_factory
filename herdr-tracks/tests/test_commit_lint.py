import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
GATES = os.path.join(HERE, "..", "gates")
TEMPLATES = os.path.join(HERE, "..", "..", "skills", "tdd-workflow", "templates")
sys.path.insert(0, GATES)
import commit_lint  # noqa: E402

SHA = "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d0"

RED = """test(policy): red — 引號不平衡要上報（#7）

指令：
  python3 -I -m unittest discover -s tests -p test_x.py

失敗輸出摘要：
  FAIL: test_unbalanced  'approve' != 'escalate'

為何因預期原因失敗：
  尚未檢查引號平衡，斷言的是判定值。

對應 seam：policy.decide_command
"""
GREEN = f"""fix(policy): 引號不平衡要上報（#7）

指令：
  python3 -I -m unittest discover -s tests -p test_x.py

通過輸出：
  Ran 4 tests ... OK

Red: {SHA}
"""
REFACTOR = f"""refactor(policy): （REFACTOR）抽出 _scan（#7）

指令：
  python3 -I -m unittest discover -s tests

整理前後測試：
  整理前 OK（Ran 10）；整理後 OK（Ran 10）

未改行為與測試檔：
  只搬動函式；git diff --name-only 沒有任何測試檔。

Green: {SHA}
"""


def drop(text, marker):
    out, skip = [], False
    for ln in text.splitlines():
        if marker in ln:
            skip = True
            continue
        if skip and ln.strip() == "":
            skip = False
            continue
        if not skip:
            out.append(ln)
    return "\n".join(out) + "\n"


class KindTest(unittest.TestCase):
    def test_kind_from_subject_and_body(self):
        self.assertEqual(commit_lint.kind(RED), "red")
        self.assertEqual(commit_lint.kind(GREEN), "green")
        self.assertEqual(commit_lint.kind(REFACTOR), "refactor")
        self.assertEqual(commit_lint.kind("docs(x): 說明（#7）\n"), "other")
        self.assertEqual(commit_lint.kind("docs(x): 說明（#7）\n\nRed: " + SHA + "\n"), "green")


class CheckTest(unittest.TestCase):
    def test_three_kinds_pass(self):
        for m in (RED, GREEN, REFACTOR):
            self.assertEqual(commit_lint.check(m), [], m[:30])

    def test_red_requires_each_body_section(self):
        for marker in ("指令：", "失敗輸出摘要：", "為何因預期原因失敗：", "對應 seam："):
            errs = commit_lint.check(drop(RED, marker))
            self.assertTrue(any(marker.rstrip("：") in e for e in errs), (marker, errs))

    def test_green_requires_command_output_and_red_sha(self):
        self.assertTrue(any("通過輸出" in e for e in commit_lint.check(drop(GREEN, "通過輸出：")) ))
        no_red = GREEN.replace("Red: " + SHA, "")
        self.assertTrue(any("Red:" in e for e in commit_lint.check(no_red)))
        short = GREEN.replace(SHA, "zzz")
        self.assertTrue(any("Red:" in e for e in commit_lint.check(short)))

    def test_feat_without_red_is_an_error(self):
        errs = commit_lint.check("feat(x): 新行為（#7）\n\n指令：\n  t\n\n通過輸出：\n  OK\n")
        self.assertTrue(any("Red:" in e for e in errs))

    def test_refactor_requires_sections_and_green_sha(self):
        for marker in ("整理前後測試：", "未改行為與測試檔："):
            self.assertTrue(commit_lint.check(drop(REFACTOR, marker)), marker)
        self.assertTrue(any("Green:" in e for e in commit_lint.check(REFACTOR.replace("Green: " + SHA, ""))))

    def test_every_commit_needs_issue_reference(self):
        self.assertTrue(any("#" in e for e in commit_lint.check(RED.replace("（#7）", ""))))
        self.assertEqual(commit_lint.check("docs(x): 說明 (#7)\n"), [])

    def test_privacy_in_message_rejected(self):
        leak = RED + "\n路徑 /ho" + "me/someone/x\n"
        self.assertTrue(any("個資" in e for e in commit_lint.check(leak)))

    def test_merge_and_comment_lines_ignored(self):
        self.assertEqual(commit_lint.check("Merge pull request #5 from o/x\n"), [])
        self.assertEqual(commit_lint.check(RED + "\n# git 的註解行不算\n"), [])


def red_with(command, summary):
    return (f"test(policy): red — 引號不平衡要上報（#7）\n\n{command}\n\n{summary}\n\n"
            "為何因預期原因失敗：\n  尚未檢查引號平衡\n\n對應 seam：policy.decide_command\n")


COMMAND = "python3 -I -m unittest discover -s tests -p test_x.py"
NAMED = "失敗輸出摘要：\n  FAIL: test_unbalanced"


class ReplayableRedTest(unittest.TestCase):
    def lint(self, message):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write(message)
        self.addCleanup(os.unlink, f.name)
        p = subprocess.run([sys.executable, "-I", os.path.join(GATES, "commit_lint.py"), f.name],
                           capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr

    def test_red_whose_command_cannot_be_replayed_is_refused(self):
        for content in (f" {COMMAND} && touch x", f" {COMMAND}; {COMMAND}", f" {COMMAND} || true", f" {COMMAND} | tee x",
                        f" {COMMAND} > out.txt", f" {COMMAND} $(id)", f"\n  {COMMAND}\n  bash run.sh", " bash run.sh",
                        "（同上一個紅燈）", "\n  （在 repo 根目錄執行全套）"):
            for colon in ("：", ":"):
                with self.subTest(content=content, colon=colon):
                    status, out = self.lint(red_with(f"指令{colon}{content}", NAMED))
                    self.assertEqual(status, 1, out)
                    self.assertIn("accept.py --replay", out)

    def test_empty_command_section_followed_by_the_next_header_is_refused(self):
        status, out = self.lint(red_with(f"指令：\n{NAMED}", "補充說明"))
        self.assertEqual(status, 1, out)
        self.assertIn("沒有「指令」段", out)

    def test_red_summary_without_a_failing_test_name_is_refused_with_a_correct_example(self):
        for colon in ("：", ":"):
            for summary in (f"失敗輸出摘要{colon}\n  FAILED (failures=1)", f"失敗輸出摘要{colon}尚未實作，所以失敗",
                            f"失敗輸出摘要{colon}\n  test_x.py 有一個案例失敗",
                            f"失敗輸出摘要{colon}\n為何因預期原因失敗：\n  test_unbalanced 尚未實作"):
                with self.subTest(summary=summary):
                    status, out = self.lint(red_with(f"指令：\n  {COMMAND}", summary))
                    self.assertEqual(status, 1, out)
                    self.assertIn("測試名稱", out)
                    self.assertRegex(out, r"指令：\n\s+python3 -I -m unittest ")
                    self.assertRegex(out, r"失敗輸出摘要：\n\s+FAIL: test_")

    def test_assertion_alone_requires_a_failure_line(self):
        for assertion in ("AssertionError: 'x' not found in 'FAIL: test_inner.T.test_inner'",
                          "AssertionError: 'FAILED tests/test_x.py::test_inner'"):
            with self.subTest(assertion=assertion):
                status, out = self.lint(red_with(f"指令：{COMMAND}", f"失敗輸出摘要：\n  {assertion}"))
                self.assertEqual(status, 1, out)
                self.assertRegex(out, r"(?m)^\s+- .*失敗輸出摘要.*FAIL: ")

    def test_pytest_failed_after_plain_assertion_is_accepted(self):
        summary = "失敗輸出摘要：\n  AssertionError: assert 0 == 1\n  FAILED tests/test_x.py::test_outer"
        status, out = self.lint(red_with("指令：python3 -m pytest", summary))
        self.assertEqual(status, 0, out)

    def test_unittest_traceback_tail_is_accepted(self):
        summary = (f"失敗輸出摘要：\n  AssertionError: 0 != 1\n  {'=' * 70}\n"
                   f"  FAIL: test_add (test_calc.CalcTest.test_add)\n  {'-' * 70}")
        status, out = self.lint(red_with(f"指令：{COMMAND}", summary))
        self.assertEqual(status, 0, out)

    def test_result_line_directly_after_assertion_text_is_accepted(self):
        for previous in ("AssertionError: 0 != 3 : output:", "E   AssertionError: 0 != 3"):
            with self.subTest(previous=previous):
                summary = f"失敗輸出摘要：\n  {previous}\n  FAIL: test_add (test_calc.CalcTest.test_add)"
                status, out = self.lint(red_with(f"指令：{COMMAND}", summary))
                self.assertEqual(status, 0, out)

    def test_unittest_single_error_progress_is_accepted(self):
        summary = f"失敗輸出摘要：\n  E\n  {'=' * 70}\n  ERROR: test_x (test_x.T.test_x)"
        status, out = self.lint(red_with(f"指令：{COMMAND}", summary))
        self.assertEqual(status, 0, out)

    def test_unittest_subpackage_import_error_is_accepted(self):
        summary = "失敗輸出摘要：\n  ERROR: sub.test_new (unittest.loader._FailedTest.sub.test_new)"
        status, out = self.lint(red_with("指令：python3 -I -m unittest discover -s tests", summary))
        self.assertEqual(status, 0, out)

    def test_pytest_dash_in_path_is_accepted(self):
        summary = "失敗輸出摘要：\n  FAILED tests/unit - api/test_calc.py::test_demo - assert False"
        status, out = self.lint(red_with("指令：python3 -m pytest", summary))
        self.assertEqual(status, 0, out)

    def test_pytest_space_in_path_is_accepted(self):
        summary = "失敗輸出摘要：\n  FAILED tests/unit tests/test_calc.py::test_demo - assert False"
        status, out = self.lint(red_with("指令：python3 -m pytest", summary))
        self.assertEqual(status, 0, out)

    def test_pytest_failure_in_bracketed_directory_is_accepted(self):
        for line in ("FAILED tests/[unit]/test_x.py::test_outer - assert False",
                     "ERROR tests/[unit]/test_x.py::T::test_outer - ValueError"):
            with self.subTest(line=line):
                status, out = self.lint(red_with("指令：python3 -m pytest", f"失敗輸出摘要：\n  {line}"))
                self.assertEqual(status, 0, out)

    def test_fullwidth_punctuation_after_failure_name_is_accepted(self):
        for suffix in ("（3 個子案例）", "，預期為 3"):
            with self.subTest(suffix=suffix):
                summary = f"失敗輸出摘要：\n  FAIL: test_add{suffix}"
                status, out = self.lint(red_with(f"指令：{COMMAND}", summary))
                self.assertEqual(status, 0, out)

    def test_failure_name_ends_at_any_separator(self):
        for suffix in ("；預期為 3", "：0 != 3", ": 0 != 3", "、test_double", ", 0 != 3"):
            with self.subTest(suffix=suffix):
                summary = f"失敗輸出摘要：\n  FAIL: test_add{suffix}"
                status, out = self.lint(red_with(f"指令：{COMMAND}", summary))
                self.assertEqual(status, 0, out)

    def test_runner_failure_lines_are_accepted(self):
        for command, line in (
            (COMMAND, "FAIL: test_outer (test_x.T.test_outer)"),
            (COMMAND, "ERROR: test_outer (test_x.T.test_outer)"),
            ("python3 -m pytest", "FAILED tests/test_x.py::T::test_outer - AssertionError"),
            ("python3 -m pytest", "ERROR tests/test_x.py::test_outer - ValueError"),
            ("python3 -m pytest", "E   AssertionError: assert 0 == 1\n  FAILED tests/test_x.py::test_outer - assert 0 == 1"),
            ("just test bats-path test/bats/x.bats", "not ok 1 opens"),
            ("go test ./...", "--- FAIL: TestSum (0.00s)"),
        ):
            with self.subTest(line=line):
                status, out = self.lint(red_with(f"指令：{command}", f"失敗輸出摘要：\n  {line}"))
                self.assertEqual(status, 0, out)

    def test_every_layout_the_replay_accepts_passes(self):
        for colon in ("：", ":"):
            for command in (f"指令{colon}{COMMAND}", f"指令{colon}\n{COMMAND}", f"指令{colon}\n  {COMMAND}",
                            f"指令{colon}\n  cd sub && PYTHONDONTWRITEBYTECODE=1 {COMMAND} 2>&1 | tail -n 5"):
                for summary in (f"失敗輸出摘要{colon}FAIL: test_unbalanced", f"失敗輸出摘要{colon}\nFAIL: test_unbalanced",
                                f"失敗輸出摘要{colon}\n  FAIL: test_unbalanced"):
                    with self.subTest(command=command, summary=summary):
                        status, out = self.lint(red_with(command, summary))
                        self.assertEqual(status, 0, out)

    def test_the_printed_example_itself_passes(self):
        _, out = self.lint("test(x): red — 沒有本文（#7）\n")
        example = "\n".join(line[4:] for line in out.split("  範例：\n", 1)[1].splitlines())
        status, out = self.lint(example.replace("#n", "#7"))
        self.assertEqual(status, 0, out)


class CliTest(unittest.TestCase):
    def test_closing_text_in_red_evidence(self):
        message = RED.replace("（#7）", "（#1166）")
        for text, allowed in (("Closes #1166", True), ("提到 #7", True),
                              ("Closes #7", False), ("Fixes org/repo#7", False),
                              ("Resolved: https://github.com/org/repo/issues/7", False)):
            with self.subTest(text=text):
                line = f"FAIL: test_unbalanced  AssertionError: '{text}'"
                result = self.run_cli(message.replace("FAIL: test_unbalanced  'approve' != 'escalate'", line))
                output = result.stdout + result.stderr
                if allowed:
                    self.assertEqual(result.returncode, 0, output)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(line, output)
                    self.assertRegex(output, "移除|拿掉|去掉|刪除|改寫|改成|改為|去除|避免|不要|省略|替換")

    def test_subject_closes_other_issue(self):
        message = RED.replace("引號不平衡要上報", "引用 Closes #8")
        result = self.run_cli(message)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message.splitlines()[0], result.stdout + result.stderr)

    def test_closing_text_in_other_commit_kinds(self):
        for kind, template in (("綠", GREEN.replace("Ran 4 tests ... OK", "{}")),
                               ("整理", REFACTOR.replace("整理前 OK（Ran 10）；整理後 OK（Ran 10）", "{}")),
                               ("調整", "test(policy): premise — 更正預期值（#7）\n\n原因：{}\n"),
                               ("其他", "docs(policy): 補充說明（#7）\n\n{}\n")):
            with self.subTest(kind=kind):
                own = self.run_cli(template.format("測試輸出 Closes #7"))
                self.assertEqual(own.returncode, 0, own.stdout + own.stderr)
                other = self.run_cli(template.format("測試輸出 Closes #8"))
                self.assertNotEqual(other.returncode, 0)
                self.assertIn("測試輸出 Closes #8", other.stdout + other.stderr)

    def test_closing_forms_refused_by_the_gate(self):
        for form, text in (("小寫", "fix #8"), ("大寫加冒號", "CLOSED: #8"),
                           ("第三人稱", "resolves #8"), ("跨行", "Closes\n  #8")):
            with self.subTest(form=form):
                result = self.run_cli(f"docs(policy): 補充說明（#7）\n\n測試輸出 {text}\n")
                self.assertNotEqual(result.returncode, 0)

    def run_cli(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        return subprocess.run([sys.executable, "-I", os.path.join(GATES, "commit_lint.py"), f.name],
                              capture_output=True, text=True)

    def test_ok_exit_0(self):
        self.assertEqual(self.run_cli(RED).returncode, 0)

    def test_bad_exit_1_with_example(self):
        p = self.run_cli("test(x): red — 沒有本文（#7）\n")
        self.assertEqual(p.returncode, 1)
        self.assertIn("範例", p.stdout + p.stderr)


class TemplateTest(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(TEMPLATES, name), encoding="utf-8") as f:
            return f.read()

    def test_templates_exist_with_required_sections(self):
        needs = {"commit-red.txt": ("test(<範圍>): red — ", "指令：", "失敗輸出摘要：", "為何因預期原因失敗：", "對應 seam："),
                 "commit-green.txt": ("<行為>", "指令：", "通過輸出：", "Red: "),
                 "commit-refactor.txt": ("（REFACTOR）", "指令：", "整理前後測試：", "未改行為與測試檔：", "Green: ")}
        for name, words in needs.items():
            text = self.read(name)
            for w in words:
                self.assertIn(w, text, (name, w))

    def test_hook_template_calls_commit_lint(self):
        text = self.read("commit-msg.sh")
        self.assertTrue(text.startswith("#!/bin/sh"))
        self.assertIn("commit_lint.py", text)
        self.assertIn('"$1"', text)


class RangeTest(unittest.TestCase):
    def test_range_mode_checks_each_commit(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))

        def git(*a, inp=None):
            return subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a],
                                  capture_output=True, text=True, input=inp, check=True).stdout.strip()
        git("init", "-q")
        open(os.path.join(d, "a"), "w").write("1")
        git("add", "a")
        git("commit", "-q", "-m", "chore: base（#7）")
        base = git("rev-parse", "HEAD")
        open(os.path.join(d, "a"), "w").write("2")
        git("add", "a")
        git("commit", "-q", "-F", "-", inp="test(x): red — 沒有本文（#7）\n")
        p = subprocess.run([sys.executable, "-I", os.path.join(GATES, "commit_lint.py"), "--repo", d, "--range", base + "..HEAD"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("red", p.stdout)


if __name__ == "__main__":
    unittest.main()
