import json
import os
from unittest.mock import patch

from test_role_switch import SwitchCase
import roles


class MixedQuotaTest(SwitchCase):
    def select_review(self, claude):
        self.priority["code_review"] = ["codex", "agy", "claude"]
        self.setting("role_switch", dict(priority=self.priority, reserve=dict(codex=10, agy=15, claude=5)))
        stats = {name: dict(remaining=value, logged_in=True, approval=True)
                 for name, value in dict(codex=9, agy=None, claude=claude).items()}
        (self.root / "weekly-quota.json").write_text(json.dumps(stats))
        with patch.dict(os.environ, HERDR_TRACKS_WEEKLY_QUOTA_COMMAND=""):
            return roles.select_role(self.ws, 919, "code_review", {"code_review": "codex"})

    def test_unknown_second_choice_does_not_disqualify_third(self):
        self.assertEqual(self.select_review(80)["code_review"], "claude")

    def test_unknown_second_choice_cannot_restore_ineligible_reviewer(self):
        with self.assertRaises(roles.NoCandidate):
            self.select_review(4)
