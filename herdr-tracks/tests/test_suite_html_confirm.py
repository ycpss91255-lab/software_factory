import unittest

import test_suite_fence_confirm as fence
import test_suite_verifier_gate as gate

PARTIAL = "只跑部分測試：test --changed (exit 0)\n"


class SuiteHtmlConfirmTest(unittest.TestCase):
    def test_pass_line_inside_other_comment_spellings_is_not_a_record(self):
        for case, (opening, closing) in {
            "text_after_opening": ("<!-- 紀錄範例", "-->"),
            "text_before_closing": ("<!--", "範例結束 -->"),
        }.items():
            with self.subTest(case=case):
                visible = f"{opening}\nRan 3 tests\n{closing}\n\n{fence.PASS}"
                self.assertEqual(gate.verdict([fence.comment(visible)]), 0)
                hidden = PARTIAL + f"{opening}\n{fence.PASS}\n{closing}"
                self.assertEqual(gate.verdict([fence.comment(hidden)]), 1)

    def test_pass_line_inside_other_pre_spellings_is_not_a_record(self):
        for case, (opening, closing) in {
            "without_code": ("<pre>", "</pre>"),
            "with_attribute": ('<pre lang="text">', "</pre>"),
            "uppercase": ("<PRE>", "</PRE>"),
        }.items():
            with self.subTest(case=case):
                visible = f"{opening}\nRan 3 tests\n{closing}\n\n{fence.PASS}"
                self.assertEqual(gate.verdict([fence.comment(visible)]), 0)
                hidden = PARTIAL + f"{opening}\n{fence.PASS}\n{closing}"
                self.assertEqual(gate.verdict([fence.comment(hidden)]), 1)


if __name__ == "__main__":
    unittest.main()
