import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import roles  # noqa: E402


class RolesTest(unittest.TestCase):
    def test_defaults(self):
        r = roles.load_roles({})
        self.assertEqual(r["coding"], "codex")
        self.assertEqual(r["supervise"], "claude")
        self.assertEqual(r["review"], "claude")
        self.assertEqual(r["triage"], "claude")
        self.assertEqual(r["research"], "agy")

    def test_override_one_role_keeps_others(self):
        r = roles.load_roles({"roles": {"coding": "agy", "review": "codex"}})
        self.assertEqual(r["coding"], "agy")
        self.assertEqual(r["review"], "codex")
        self.assertEqual(r["research"], "agy")

    def test_unsupported_agent_is_clear_error(self):
        with self.assertRaises(ValueError) as cm:
            roles.load_roles({"roles": {"coding": "gemini"}})
        msg = str(cm.exception)
        self.assertIn("coding", msg)
        self.assertIn("gemini", msg)
        self.assertIn("claude", msg)

    def test_unknown_role_name_is_error(self):
        with self.assertRaises(ValueError) as cm:
            roles.load_roles({"roles": {"cooking": "codex"}})
        self.assertIn("cooking", str(cm.exception))

    def test_kind_for(self):
        r = roles.load_roles({"roles": {"coding": "agy"}})
        self.assertEqual(roles.kind_for("coding", r), "agy")
        with self.assertRaises(ValueError):
            roles.kind_for("nope", r)


if __name__ == "__main__":
    unittest.main()
