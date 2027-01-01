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

    REAL_GUIDED = ["issue-lint-since", "target-repo", "herdr-space", "workspace-code",
                   "sandbox-consent", "role-switch", "role-chain", "same-vendor-override"]
    ASKED_WITHOUT_CONFIG = ["issue-lint-since", "target-repo", "herdr-space", "workspace-code"]

    def test_builtin_guided_items_are_only_the_real_ones_and_no_demo(self):
        names = [i.name for i in init.items()]
        self.assertNotIn("guided-demo", names)
        self.assertEqual([i.name for i in init.items() if i.questions], self.REAL_GUIDED)

    def test_builtin_dry_run_asks_only_the_real_guided_items(self):
        plan = init.run(self.ws, home=self.home)
        self.assertEqual([r["name"] for r in plan["items"] if r["action"] == "ask"], self.ASKED_WITHOUT_CONFIG)

    def test_use_check_is_blocked_while_a_guided_item_is_unanswered_and_passes_once_it_is_done(self):
        states = {i.name: "missing" for i in init.items() if i.questions}
        complete_marker(self.ws, states=states)
        res = use_check.check(self.ws)
        self.assertFalse(res["ok"], res)
        complete_marker(self.ws)
        self.assertTrue(use_check.check(self.ws)["ok"])


if __name__ == "__main__":
    unittest.main()
