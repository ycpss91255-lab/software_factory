import unittest
from pathlib import Path

import _paths
import policy


class LeadPolicyTest(unittest.TestCase):
    def test_default_authorizes_only_two_complete_categories(self):
        rules = policy.load().get("lead_whitelist", {})
        self.assertEqual(set(rules), {"strengthen_tests", "stash_builder"})
        for name, rule in rules.items():
            self.assertTrue(rule["script"])
            self.assertTrue(rule["checks"])
            path = Path(_paths.tmpdir()) / "policy.toml"
            for data in ("", "[lead_whitelist", f'[lead_whitelist.{name}]\nscript = "{rule["script"]}"',
                         f'[lead_whitelist.{name}]\nchecks = []', '[lead_whitelist.unknown]\nscript = "unknown.py"\nchecks = ["ok"]'):
                path.write_text("version = 1\n" + data, encoding="utf-8")
                try:
                    loaded = policy.load(path)
                except ValueError:
                    continue
                self.assertFalse(loaded.get("lead_whitelist"), data)
