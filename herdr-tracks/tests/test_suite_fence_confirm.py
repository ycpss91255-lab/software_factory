import unittest

import test_suite_verifier_gate as gate

PASS = "完整測試通過：test --all (exit 0)"


def comment(narrative):
    record = gate.record()
    record["body"] = narrative + "\n" + record["body"].split("\n", 1)[1]
    return record


class SuiteFenceConfirmTest(unittest.TestCase):
    def test_pass_line_inside_html_comment_is_not_a_record(self):
        block = f"<!--\n{PASS}\n-->"
        visible = f"<!--\nRan 3 tests\n-->\n\n{PASS}"
        self.assertEqual(gate.verdict([comment(visible)]), 0)
        partial = "只跑部分測試：test --changed (exit 0)\n" + block
        self.assertEqual(gate.verdict([comment(partial)]), 1)

    def test_pass_line_inside_html_code_is_not_a_record(self):
        block = f"<pre><code>\n{PASS}\n</code></pre>"
        visible = f"<pre><code>\nRan 3 tests\n</code></pre>\n\n{PASS}"
        self.assertEqual(gate.verdict([comment(visible)]), 0)
        partial = "只跑部分測試：test --changed (exit 0)\n" + block
        self.assertEqual(gate.verdict([comment(partial)]), 1)

    def test_pass_line_in_any_fenced_block_is_not_a_record(self):
        real = "相關輸出：\n```text\nRan 3 tests\n```\n" + PASS
        self.assertEqual(gate.verdict([comment(real)]), 0)
        for case, example in {
            "tilde_fence": f"~~~text\n{PASS}\n~~~",
            "nested_backticks": f"````markdown\n```text\n{PASS}\n```\n````",
            "indented_fence": f"  ```text\n{PASS}\n  ```",
        }.items():
            with self.subTest(case=case):
                narrative = "只跑部分測試：test --changed (exit 0)\n紀錄範例：\n" + example
                self.assertEqual(gate.verdict([comment(narrative)]), 1)
