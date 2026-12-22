import json
from unittest.mock import patch

import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens


class UnknownReviewer(ScriptedScreens):
    def __init__(self, recover):
        super().__init__([])
        self.times = [0, 89, 91]
        self.now = 0
        self.recover = recover

    def drive(self, argv):
        if argv[argv.index("--name") + 1].endswith("-review-spec"):
            self.now = self.times.pop(0) if self.times else self.now + 1
            if not self.recover or self.now < 89:
                return 3, json.dumps(dict(status="blocked", reason="unknown", screen="..."))
        return super().drive(argv)


class ReviewerGraceTest(ScriptedCase):
    def test_unknown_reviewer_screen_is_polled_until_recovery_or_grace_expiry(self):
        for recover in (True, False):
            with self.subTest(recover=recover):
                self.screen = UnknownReviewer(recover)
                tmp = _paths.tmpdir()
                with patch("time.time", lambda: 1700000000 + self.screen.now):
                    if recover:
                        self.completed(tmp)
                    else:
                        rc, result = self.cli(tmp)
                        self.assertIn(rc, (2, 3), result)
                        self.assertFalse(self.screen.reviewed)
                        self.assertGreaterEqual(self.screen.now, 90)
                        self.assertIn("needs-coordinator", self.screen.labels)
                self.assertEqual(self.screen.events, [])
