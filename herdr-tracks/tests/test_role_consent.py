import json
from pathlib import Path

from test_init_role_chain import Base, init


class RoleConsentTest(Base):
    def test_explicit_consent_and_revision(self):
        self.config('[roles]\ncoding="codex"\n')
        self.assertIn("role-switch", [item.name for item in init.items()])
        record = Path(self.ws, ".herdr-tracks/settings/role_switch.json")
        for reserve, answer in [(10, "n"), (10, "y"), (25, "y")]:
            policy = {"priority": {"coding": ["codex", "agy"]},
                      "reserve": {"codex": reserve, "agy": 15}}
            self.interact(json.dumps(policy) + "\n" + answer + "\n", ["role-switch"])
            if answer == "n":
                self.assertFalse(record.exists())
            else:
                self.assertEqual(json.loads(record.read_text())["value"], policy)

    def test_user_can_disable_switching_in_init(self):
        self.config('[roles]\ncoding="codex"\n')
        record = Path(self.ws, ".herdr-tracks/settings/role_switch.json")
        _, output = self.interact('{"enabled": false}\ny\n', ["role-switch"])
        self.assertTrue(record.exists(), output)
        self.assertEqual(json.loads(record.read_text())["value"], {"enabled": False})
