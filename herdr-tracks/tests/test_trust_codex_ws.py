import os
import tomllib
import unittest

from init_helpers import WsCase, init

CODEX = os.path.join(".codex", "config.toml")


def row(plan):
    return [i for i in plan["items"] if i["name"] == "trust"][0]


class CodexTrustsOnlyWsTest(WsCase):
    def go(self, **kw):
        if kw.get("consent") is True:
            kw.update(apply_only={"trust"}, options={"interactive": True})
        return init.run(self.ws, home=self.home, only=["trust"], **kw)

    def codex_projects(self):
        with open(os.path.join(self.home, CODEX), "rb") as f:
            return sorted((tomllib.load(f).get("projects") or {}))

    def test_codex_is_trusted_only_at_ws(self):
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")
        self.assertEqual(self.codex_projects(), [self.ws])

    def test_dry_run_plans_no_codex_record_for_the_target(self):
        plan = self.go()
        detail = row(plan)["detail"]
        self.assertIn(f"codex: {self.ws}", detail)
        self.assertNotIn(f"codex: {os.path.join(self.ws, 'src')}", detail)

    def test_codex_record_for_the_target_is_not_required(self):
        self.go(dry_run=False, consent=True)
        self.assertEqual(row(self.go())["state"], "done")


if __name__ == "__main__":
    unittest.main()
