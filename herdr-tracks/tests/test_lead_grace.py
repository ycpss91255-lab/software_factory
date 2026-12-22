import json
from unittest.mock import patch

import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens


class UnknownScreens(ScriptedScreens):
    def __init__(self, recover):
        super().__init__([])
        self.times = [0, 89, 91]
        self.now = 0
        self.recover = recover

    def drive(self, argv):
        if argv[argv.index("--name") + 1].endswith("-builder"):
            self.now = self.times.pop(0)
            if not self.recover or self.now < 89:
                return 3, json.dumps(dict(status="blocked", reason="unknown", screen="..."))
        return super().drive(argv)


class GraceTest(ScriptedCase):
    def test_poll_until_recovery_or_grace_expiry(self):
        for recover in (True, False):
            with self.subTest(recover=recover):
                self.screen = UnknownScreens(recover)
                tmp = _paths.tmpdir()
                with patch("time.time", lambda: 1700000000 + self.screen.now):
                    if recover:
                        self.completed(tmp)
                    else:
                        self.escalated(tmp)
                        self.assertEqual(self.screen.now, 91)
                        self.assertIn("needs-coordinator", self.screen.labels)
                self.assertEqual(self.screen.events, [])
