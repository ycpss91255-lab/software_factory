import json
from pathlib import Path
from unittest.mock import patch

import test_approve_in_process
from test_init_role_chain import Base
from test_lead_local_weekly import LocalCase


class UnknownConsentTest(Base):
    def test_record_explicit_unknown_list(self):
        self.config('[roles]\ncoding="codex"\n')
        policy = dict(priority=dict(code_review=["codex", "agy", "claude"]),
                      reserve=dict(codex=10, agy=15, claude=5), allow_unknown=["agy"])
        _, output = self.interact(json.dumps(policy) + "\ny\n", ["role-switch"])
        file = Path(self.ws, ".herdr-tracks/settings/role_switch.json")
        self.assertTrue(file.exists(), output)
        self.assertEqual(json.loads(file.read_text())["value"], policy)


class UnknownDispatchTest(LocalCase):
    def test_only_consented_unknown_can_replace_low_reviewer(self):
        self.policy(allow_unknown=["agy"])
        self.codex(99)
        self.claude(20)
        self.completed(self.tmp)
        self.assertEqual(set(self.reviewers()), {"agy"})

    def test_missing_executable_disqualifies_consented_unknown(self):
        self.policy(allow_unknown=["agy"])
        (self.bin / "agy").unlink()
        self.codex(99)
        self.claude(20)
        config = test_approve_in_process.BASE_CFG.replace('research="agy"', 'research="claude"')
        with patch.object(test_approve_in_process, "BASE_CFG", config):
            self.completed(self.tmp)
        self.assertEqual(set(self.reviewers()), {"claude"})
