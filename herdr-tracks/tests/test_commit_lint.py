"""commit 訊息格式檢查與範本（#226）：紅、綠、整理三種 commit 的主旨與必填本文；SHA 引用。
全部以字串與臨時 repo 測試，不連 GitHub。"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
GATES = os.path.join(HERE, "..", "gates")
TEMPLATES = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow", "templates")
sys.path.insert(0, GATES)
import commit_lint  # noqa: E402

SHA = "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d0"

RED = """test(policy): red — 引號不平衡要上報（#7）

指令：
  python3 -I -m unittest discover -s tests -p test_x.py

失敗輸出摘要：
  FAIL test_unbalanced  'approve' != 'escalate'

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
    """移除含 marker 的那一行，其下一行起到下一個空行為止的內容也移除。"""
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


class CliTest(unittest.TestCase):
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
