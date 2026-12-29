import json
import unittest
from pathlib import Path

import _paths
import policy


class PartialWhitelist(unittest.TestCase):
    def test_only_complete_listed_categories_are_authorized(self):
        rules = policy.load().get("lead_whitelist", {})
        self.assertIn("stash_builder", rules)
        script = json.dumps(rules["stash_builder"]["script"])
        checks = json.dumps(rules["stash_builder"]["checks"])
        path = Path(_paths.tmpdir()) / "policy.toml"

        def load(body):
            path.write_text(f"version = 1\n[lead_whitelist.stash_builder]\n{body}\n", encoding="utf-8")
            try:
                return set(policy.load(path).get("lead_whitelist", {}))
            except ValueError:
                return set()

        self.assertEqual(load(f"script = {script}\nchecks = {checks}"), {"stash_builder"})
        for body in (f"script = {script}\nchecks = []", f'script = ""\nchecks = {checks}',
                     f"script = {script}\nchecks = {script}", f"script = {script}\nchecks = [1]"):
            self.assertEqual(load(body), set(), body)


if __name__ == "__main__":
    unittest.main()
