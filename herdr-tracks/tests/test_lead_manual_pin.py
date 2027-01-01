import json
import os
from pathlib import Path
from unittest.mock import patch

from test_lead_auto_roles import AutoCase
import roles


class ManualPinTest(AutoCase):
    def dispatch(self, remaining):
        self.update(90)
        answer = self.answer

        def switch(argv):
            if self.calls[-1][0] == "builder":
                args = ["switch", "--ws", str(self.root.parent), "--config", str(Path(self.tmp, "c.toml")),
                        "--reason", "指定審查", "--quota", json.dumps(dict(claude=80)),
                        "--changes", json.dumps(dict(code_review="claude"))]
                with patch.dict(os.environ, HERDR_TRACKS_ROLE="coordinator"):
                    self.assertEqual(roles.main(args), 0)
                self.update(90, claude=remaining)
            return answer(argv)

        self.answer = switch
        self.cli(self.tmp)

    def test_manual_review_survives_priority(self):
        self.dispatch(80)
        self.assertIn(("review-spec", "claude"), self.calls)
        self.assertIn(("review-standards", "claude"), self.calls)

    def test_low_manual_choice_replaced(self):
        self.dispatch(4)
        self.assertIn(("review-spec", "codex"), self.calls)
