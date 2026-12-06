import unittest

import _paths  # noqa: F401
import roles  # noqa: E402

DEFAULT = {"test_writers": ["codex", "claude"], "acceptance": "claude", "code_review": "codex", "final_review": "claude"}


def chain(**given):
    return roles.load_chain({"roles": given})


class ChainDefaultsTest(unittest.TestCase):
    def test_no_config_gives_the_141_default_chain(self):
        self.assertEqual(roles.load_chain({}), DEFAULT)
        self.assertEqual(roles.load_chain(None), DEFAULT)
        self.assertEqual(roles.load_chain({"roles": {}}), DEFAULT)

    def test_test_writers_keep_count_and_order(self):
        self.assertEqual(chain(test_writers=["claude"])["test_writers"], ["claude"])
        self.assertEqual(chain(test_writers=["Claude", " codex ", "Antigravity"])["test_writers"], ["claude", "codex", "agy"])
        self.assertEqual(chain(test_writers=["claude", "codex"])["test_writers"], ["claude", "codex"])

    def test_single_roles_are_canonicalized(self):
        c = chain(acceptance="Claude-Code", code_review="OpenAI", final_review=" AGY ")
        self.assertEqual((c["acceptance"], c["code_review"], c["final_review"]), ("claude", "codex", "agy"))

    def test_load_roles_accepts_chain_keys_and_keeps_its_shape(self):
        r = roles.load_roles({"roles": {"coding": "codex", "test_writers": ["codex", "claude"], "acceptance": "claude",
                                        "code_review": "codex", "final_review": "claude"}})
        self.assertEqual(set(r), set(roles.DEFAULT_ROLES))
        self.assertEqual(r["coding"], "codex")

    def test_unknown_role_is_still_an_error(self):
        with self.assertRaises(ValueError):
            roles.load_roles({"roles": {"test_writer": ["codex"]}})
        with self.assertRaises(ValueError):
            roles.load_chain({"roles": {"final_reviewer": "claude"}})


class ChainValidationTest(unittest.TestCase):
    def test_bad_test_writers_fail_with_the_key_name(self):
        for bad in ([], "codex", ["codex", "codex"], ["codex", "OpenAI"], ["gemini"], [1], [""], None, {"a": "codex"}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as cm:
                    chain(test_writers=bad)
                self.assertIn("test_writers", str(cm.exception))

    def test_bad_single_roles_fail_with_the_key_name(self):
        for key in ("acceptance", "code_review", "final_review"):
            for bad in ("", "gemini", ["claude"], 1, None):
                with self.subTest(key=key, bad=bad):
                    with self.assertRaises(ValueError) as cm:
                        chain(**{key: bad})
                    self.assertIn(key, str(cm.exception))


class LegacyConfigTest(unittest.TestCase):
    def test_old_review_key_maps_to_acceptance_and_final_review(self):
        c = roles.load_chain({"roles": {"coding": "claude", "review": "codex"}})
        self.assertEqual(c, {"test_writers": ["codex", "claude"], "acceptance": "codex", "code_review": "codex",
                             "final_review": "codex"})

    def test_explicit_chain_keys_win_over_the_old_review_key(self):
        c = roles.load_chain({"roles": {"review": "agy", "acceptance": "claude", "final_review": "claude"}})
        self.assertEqual((c["acceptance"], c["final_review"]), ("claude", "claude"))

    def test_pilot_shape_without_chain_keys_reads_the_default_chain(self):
        cfg = {"roles": {"coding": "codex", "supervise": "claude", "review": "claude", "triage": "claude", "research": "agy"}}
        self.assertEqual(roles.load_chain(cfg), DEFAULT)


if __name__ == "__main__":
    unittest.main()
