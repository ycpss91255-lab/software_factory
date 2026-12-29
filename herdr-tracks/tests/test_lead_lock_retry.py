import fcntl
from pathlib import Path

from test_lead_restart import ScriptedCase


class LockRetryTest(ScriptedCase):
    def wait(self, seconds):
        super().wait(seconds)
        if self.release:
            fcntl.flock(self.probe, fcntl.LOCK_UN)

    def test_retry_before_reporting_another_running_team(self):
        for self.release in (True, False):
            with self.subTest(release=self.release):
                tmp = self.start([])
                path = Path(tmp, "box", "lead-7.lock")
                path.parent.mkdir(exist_ok=True)
                with path.open("a") as self.probe:
                    fcntl.flock(self.probe, fcntl.LOCK_EX)
                    if self.release:
                        self.completed(tmp)
                    else:
                        rc, result = self.cli(tmp)
                        self.assertEqual(rc, 4, result)
                        self.assertEqual(result["reason"], "running")
                        self.assertFalse(self.screen.built)
                    self.assertGreater(getattr(self.screen, "waited", 0), 0)
                    self.assertEqual(self.screen.events, [])
