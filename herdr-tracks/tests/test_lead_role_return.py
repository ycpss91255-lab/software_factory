import json

import test_lead_run as tlr
from test_lead_auto_roles import AutoCase


class ReturnTest(AutoCase):
    def test_same_role_returns_to_first_choice_after_reset(self):
        answer = self.answer
        item = dict(file="x.py", issue="漏報", fix="補上", severity="major", role="builder", needs_decision="none",
                    repro=dict(command="python3 -I x.py", output="AssertionError", sha="a" * 7))

        def reset(argv):
            if not argv[argv.index("--name") + 1].endswith("-review-spec"):
                return answer(argv)
            self.answer = answer
            self.update(95)
            return 0, json.dumps(tlr.ok(tlr.finding("spec", [item]))[1])

        self.answer = reset
        self.cli(self.tmp)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["agy", "codex"])
