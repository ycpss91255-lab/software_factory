"""issue 的 Test seams：寫程式前先約定要測的公開介面；沒有約定就不能進入 builder 階段（#121）。"""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
try:
    import seams  # noqa: E402
except ImportError:  # 紅燈階段：模組尚未存在，個別測試會各自失敗
    seams = None
TEMPLATE = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow", "templates", "issue.md")

BODY = """## 任務目標
做 demo

## Test seams
- demo.run(x)｜抓得到：輸入輸出對應與空輸入｜抓不到：效能
- demo.cli --json｜抓得到：參數解析｜抓不到：與實際檔案系統的互動

## 驗收標準
- [ ] 可以跑
"""


class ParseSeamsTest(unittest.TestCase):
    def test_parses_each_line_into_three_fields(self):
        got, errs = seams.parse_seams(BODY)
        self.assertEqual(errs, [])
        self.assertEqual(got[0], {"interface": "demo.run(x)", "catches": "輸入輸出對應與空輸入", "misses": "效能"})
        self.assertEqual(len(got), 2)

    def test_missing_section_is_error(self):
        got, errs = seams.parse_seams("## 任務目標\n做 demo\n")
        self.assertEqual(got, [])
        self.assertTrue(any("Test seams" in e for e in errs))

    def test_empty_section_is_error(self):
        got, errs = seams.parse_seams("## Test seams\n\n## 驗收標準\n- [ ] x\n")
        self.assertEqual(got, [])
        self.assertTrue(errs)

    def test_line_without_misses_is_error(self):
        got, errs = seams.parse_seams("## Test seams\n- demo.run(x)｜抓得到：輸入輸出\n")
        self.assertTrue(any("抓不到" in e for e in errs))
        self.assertEqual(got, [])

    def test_stops_at_next_section(self):
        got, _ = seams.parse_seams(BODY)
        self.assertNotIn("可以跑", json.dumps(got, ensure_ascii=False))

    def test_cli_prints_json_and_exit_codes(self):
        tool = os.path.join(HERE, "..", "shared", "seams.py")
        ok = subprocess.run([sys.executable, "-I", tool], input=BODY, capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(len(json.loads(ok.stdout)), 2)
        bad = subprocess.run([sys.executable, "-I", tool], input="沒有 seam", capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)


class TemplateTest(unittest.TestCase):
    def test_issue_template_has_test_seams_field_and_example(self):
        text = open(TEMPLATE, encoding="utf-8").read()
        self.assertIn("## Test seams", text)
        self.assertIn("抓得到", text)
        self.assertIn("抓不到", text)
        got, errs = seams.parse_seams(text)  # 範例本身要能被解析
        self.assertEqual(errs, [])
        self.assertTrue(got)


if __name__ == "__main__":
    unittest.main()
