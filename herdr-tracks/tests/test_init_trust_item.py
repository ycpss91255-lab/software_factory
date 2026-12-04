"""init 的 trust 項目（#250）：掛入註冊表，沿用 trust.py 的邏輯與 init 角色的範圍（只信任 ws 與 ws/src）。
全部用臨時 HOME，不碰真實的 claude／codex／agy 設定。"""
import json
import os
import unittest

from init_helpers import WsCase, init, snapshot

CLAUDE = ".claude.json"
CODEX = os.path.join(".codex", "config.toml")
AGY = os.path.join(".gemini", "antigravity-cli", "settings.json")


def item(plan, name):
    return [i for i in plan["items"] if i["name"] == name][0]


class TrustItemTest(WsCase):
    def run_init(self, **kw):
        return init.run(self.ws, home=self.home, only=["trust"], **kw)

    def test_trust_is_registered_in_the_builtin_registry(self):
        names = [i.name for i in init.items()]
        self.assertIn("trust", names)
        t = [i for i in init.items() if i.name == "trust"][0]
        self.assertGreaterEqual(t.version, 1)
        self.assertFalse(t.writes_repo)

    def test_dry_run_reports_missing_and_writes_nothing(self):
        before = snapshot(self.tmp)
        plan = self.run_init()
        self.assertEqual(snapshot(self.tmp), before)
        row = item(plan, "trust")
        self.assertEqual(row["state"], "missing")
        self.assertIn(self.ws, row["detail"])
        self.assertIn(os.path.join(self.ws, "src"), row["detail"])

    def test_apply_trusts_ws_root_and_src_for_all_three_agents(self):
        plan = self.run_init(dry_run=False, consent=True)
        self.assertEqual(item(plan, "trust")["state"], "done")
        with open(os.path.join(self.home, CLAUDE), encoding="utf-8") as f:
            projs = json.load(f)["projects"]
        self.assertEqual(sorted(projs), sorted([self.ws, os.path.join(self.ws, "src")]))
        self.assertTrue(os.path.isfile(os.path.join(self.home, CODEX)))
        self.assertTrue(os.path.isfile(os.path.join(self.home, AGY)))

    def test_second_run_changes_nothing(self):
        self.run_init(dry_run=False, consent=True)
        snap = snapshot(self.tmp)
        plan = self.run_init(dry_run=False, consent=True)
        self.assertEqual(snapshot(self.tmp), snap)
        self.assertEqual(item(plan, "trust")["action"], "skip")

    def test_no_consent_leaves_home_untouched(self):
        before = snapshot(self.tmp)
        for c in (None, False, "", "y"):
            with self.assertRaises(init.ConsentRequired):
                self.run_init(dry_run=False, consent=c)
        self.assertEqual(snapshot(self.tmp), before)

    def test_unparsable_agent_config_is_a_conflict_and_is_not_modified(self):
        os.makedirs(self.home, exist_ok=True)
        p = os.path.join(self.home, CLAUDE)
        with open(p, "w", encoding="utf-8") as f:
            f.write("{壞掉")
        plan = self.run_init(dry_run=False, consent=True)
        row = item(plan, "trust")
        self.assertEqual((row["state"], row["action"]), ("conflict", "manual"))
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{壞掉")

    def test_partially_trusted_is_missing_not_done(self):
        self.run_init(dry_run=False, consent=True)
        with open(os.path.join(self.home, CLAUDE), encoding="utf-8") as f:
            d = json.load(f)
        del d["projects"][os.path.join(self.ws, "src")]
        with open(os.path.join(self.home, CLAUDE), "w", encoding="utf-8") as f:
            json.dump(d, f)
        self.assertEqual(item(self.run_init(), "trust")["state"], "missing")


if __name__ == "__main__":
    unittest.main()
