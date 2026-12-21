import unittest

import _paths  # noqa: F401
from test_body_lint import body_lint
from test_handoff import blk, handoff


class CheckCommentCase(unittest.TestCase):
    def check(self, body):
        self.assertTrue(callable(getattr(body_lint, "check_comment", None)), "缺少留言判定")
        return body_lint.check_comment(body)


class HandoffItemTest(CheckCommentCase):
    def test_unmarked_speculation_in_handoff_items_rejected(self):
        def comment(field, item):
            return handoff.render("查核完成 demo.py:7", blk(**{field: [item]}))

        def decision(summary):
            return {"id": "d1", "kind": "approve", "by": "supervisor", "summary": summary}

        self.assertEqual(self.check(comment("blockers", "缺少測試 demo.py:7")), [])
        self.assertEqual(self.check(comment("blockers", "未驗證：可能缺少測試 demo.py:7")), [])
        self.assertEqual(self.check(comment("decisions", decision("退回 demo.py:7"))), [])
        for word in ("應該是", "可能", "推定", "推測", "大概", "或許", "看起來"):
            item = f"{word}缺少測試 demo.py:7"
            for field in ("decisions", "blockers"):
                self.assertTrue(self.check(comment(field, item)), (field, word))
            self.assertTrue(self.check(comment("decisions", decision(item))), word)


if __name__ == "__main__":
    unittest.main()
