"""內建註冊表不得含「需要使用者回答」的項目（#252 追加，因 #251 use 預檢要求標記內所有已註冊項目都 done）：
init 自己寫不了引導式項目的答案，內建若有就永遠有缺項、標記永遠無法完成、use 預檢永遠擋下。
示範項目只存在於測試與文件範例，以 registry= 或測試包裝注入。"""
import os
import tempfile
import unittest

from init_helpers import WsCase, complete_marker, init

import use_check


class BuiltinRegistryTest(WsCase):
    def setUp(self):
        super().setUp()
        init.reset_registry()
        self.addCleanup(init.reset_registry)

    def test_builtin_items_have_no_guided_questions_and_no_demo(self):
        names = [i.name for i in init.items()]
        self.assertNotIn("guided-demo", names)
        self.assertEqual([i.name for i in init.items() if i.questions], [])

    def test_builtin_dry_run_has_no_ask_rows(self):
        plan = init.run(self.ws, home=self.home)
        self.assertEqual([r["name"] for r in plan["items"] if r["action"] == "ask"], [])

    def test_use_check_passes_when_init_completed_everything_it_can_write(self):
        # init 能完成的 = 沒有引導式題目的項目；有題目的項目 init 寫不了，只能維持 missing
        states = {i.name: "missing" for i in init.items() if i.questions}
        complete_marker(self.ws, states=states)
        res = use_check.check(self.ws)
        self.assertTrue(res["ok"], res)


if __name__ == "__main__":
    unittest.main()
