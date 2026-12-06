import unittest

import _paths  # noqa: F401
import preflight  # noqa: E402
import roles  # noqa: E402

BASE = {"admin": "adm", "lead": "led", "builder": "bld", "reviewer": "rev"}


def cfg_with(**extra):
    return {"forge": {"accounts": {**BASE, **extra}}}


class ChainAccountKeysTest(unittest.TestCase):
    def test_new_account_keys_are_accepted(self):
        out = roles.resolve_accounts(cfg_with(test_writer="tw", acceptance="acc", final_reviewer="fin"))
        self.assertEqual((out["test_writer"], out["acceptance"], out["final_reviewer"]), ("tw", "acc", "fin"))

    def test_new_keys_do_not_fall_back(self):
        out = roles.resolve_accounts({"forge": {"accounts": {"supervisor": "sup", "builder": "bld", "tester": "tst"}}})
        for key in ("test_writer", "acceptance", "final_reviewer"):
            self.assertNotIn(key, out)

    def test_distinct_accounts_pass(self):
        self.assertEqual(roles.check_separation(cfg_with(test_writer="tw", acceptance="acc", final_reviewer="fin")), [])


class ChainAccountSeparationTest(unittest.TestCase):
    def test_opposite_stance_pairs_must_differ(self):
        for extra, pair in (({"test_writer": "bld"}, ("builder", "test_writer")),
                            ({"acceptance": "BLD"}, ("builder", "acceptance")),
                            ({"final_reviewer": "bld"}, ("builder", "final_reviewer")),
                            ({"final_reviewer": "Led"}, ("lead", "final_reviewer"))):
            with self.subTest(extra=extra):
                v = roles.check_separation(cfg_with(**extra))
                self.assertIn(pair, [x[:2] for x in v])

    def test_checkers_of_the_builder_may_share(self):
        v = roles.check_separation(cfg_with(test_writer="chk", acceptance="chk", final_reviewer="chk"))
        self.assertEqual(v, [])

    def test_custom_separation_can_name_new_roles(self):
        cfg = cfg_with(test_writer="chk", acceptance="chk")
        cfg["forge"]["separation"] = [["test_writer", "acceptance"]]
        self.assertEqual([x[:2] for x in roles.check_separation(cfg)], [("test_writer", "acceptance")])

    def test_preflight_lists_the_new_pairs(self):
        cfg = {**cfg_with(final_reviewer="bld"), "roles": {}}
        cfg["forge"]["type"] = "none"
        out = preflight.collect(cfg, run=lambda *a, **k: (1, "", ""), which=lambda c: None)
        bad = [x[1] for x in out if not x[0]]
        self.assertIn("帳號分離：builder≠final_reviewer", bad)


if __name__ == "__main__":
    unittest.main()
