import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import roles  # noqa: E402


def cfg(accounts, separation=None):
    f = {"accounts": accounts}
    if separation is not None:
        f["separation"] = separation
    return {"forge": f}


BASE = {"admin": "a", "supervisor": "s", "builder": "b"}


class ResolveAccountsTest(unittest.TestCase):
    def test_explicit_accounts_kept(self):
        r = roles.resolve_accounts(cfg(dict(BASE, reviewer="r", tester="t", researcher="x")))
        self.assertEqual(r["reviewer"], "r")
        self.assertEqual(r["tester"], "t")
        self.assertEqual(r["researcher"], "x")

    def test_unset_roles_fall_back_to_supervisor(self):
        r = roles.resolve_accounts(cfg(BASE))
        self.assertEqual(r["reviewer"], "s")
        self.assertEqual(r["researcher"], "s")

    def test_unset_tester_is_not_resolved(self):
        self.assertNotIn("tester", roles.resolve_accounts(cfg(BASE)))

    def test_admin_and_builder_do_not_fall_back(self):
        r = roles.resolve_accounts(cfg({"supervisor": "s"}))
        self.assertNotIn("admin", r)
        self.assertNotIn("builder", r)

    def test_unknown_account_role_is_error(self):
        with self.assertRaises(ValueError) as cm:
            roles.resolve_accounts(cfg(dict(BASE, cook="c")))
        self.assertIn("cook", str(cm.exception))

    def test_no_forge_section(self):
        self.assertEqual(roles.resolve_accounts({}), {})


class SeparationTest(unittest.TestCase):
    def test_distinct_accounts_pass(self):
        self.assertEqual(roles.check_separation(cfg(dict(BASE, reviewer="r", tester="t"))), [])

    def test_builder_equals_tester_fails(self):
        v = roles.check_separation(cfg(dict(BASE, tester="b")))
        self.assertEqual(v, [("builder", "tester", "b")])

    def test_builder_equals_reviewer_fails(self):
        v = roles.check_separation(cfg(dict(BASE, reviewer="b")))
        self.assertIn(("builder", "reviewer", "b"), v)

    def test_builder_equals_supervisor_fails(self):
        v = roles.check_separation(cfg(dict(BASE, supervisor="b")))
        self.assertIn(("builder", "supervisor", "b"), v)

    def test_fallback_causing_equality_is_detected(self):
        # supervisor=builder；reviewer 未設定而回退到 supervisor，也要被偵測
        v = roles.check_separation(cfg({"admin": "a", "supervisor": "b", "builder": "b"}))
        self.assertIn(("builder", "reviewer", "b"), v)

    def test_unset_tester_adds_no_violation(self):
        self.assertEqual(roles.check_separation(cfg(BASE)), [])

    def test_separation_override_replaces_defaults(self):
        c = cfg(dict(BASE, reviewer="b"), separation=[["builder", "tester"]])
        self.assertEqual(roles.check_separation(c), [])

    def test_separation_override_adds_pair(self):
        c = cfg(dict(BASE, reviewer="r"), separation=[["admin", "builder"], ["reviewer", "admin"]])
        self.assertEqual(roles.check_separation(c), [])
        c = cfg(dict(BASE, reviewer="a"), separation=[["reviewer", "admin"]])
        self.assertEqual(roles.check_separation(c), [("reviewer", "admin", "a")])


if __name__ == "__main__":
    unittest.main()
