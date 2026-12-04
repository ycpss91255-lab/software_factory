"""內建註冊表的引導式項目只准真實、使用者答得出來的項目（#252 追加、#242 修訂）：
use 預檢要求標記內所有已註冊項目都 done，所以內建若有「永遠無法完成」的示範項目（guided-demo）會讓 use 預檢永遠擋下；
示範項目只存在於測試與文件範例，以 registry= 或測試包裝注入。
#242 起內建有一個真實的引導式項目 issue-lint-since（使用者回答後即完成，缺少時 use 預檢擋下是預期行為，#236「use 缺項不啟動」）。"""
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

    REAL_GUIDED = ["issue-lint-since"]

    def test_builtin_guided_items_are_only_the_real_ones_and_no_demo(self):
        names = [i.name for i in init.items()]
        self.assertNotIn("guided-demo", names)
        self.assertEqual([i.name for i in init.items() if i.questions], self.REAL_GUIDED)

    def test_builtin_dry_run_asks_only_the_real_guided_items(self):
        plan = init.run(self.ws, home=self.home)
        self.assertEqual([r["name"] for r in plan["items"] if r["action"] == "ask"], self.REAL_GUIDED)

    def test_use_check_passes_when_init_completed_everything_it_can_write(self):
        # init 能完成的 = 沒有引導式題目的項目；有題目的項目 init 寫不了，只能維持 missing
        states = {i.name: "missing" for i in init.items() if i.questions}
        complete_marker(self.ws, states=states)
        res = use_check.check(self.ws)
        self.assertTrue(res["ok"], res)


if __name__ == "__main__":
    unittest.main()
