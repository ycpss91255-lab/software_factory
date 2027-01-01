import json
import time
from pathlib import Path
from unittest.mock import patch

from test_lead_auto_roles import AutoCase
from test_lead_run import GOOD_BUILD, ok
from test_red_by_tester_chain import WROTE, val


class ConflictQuotaWaitTest(AutoCase):
    def wait(self, seconds):
        super().wait(seconds)
        self.now += seconds
        self.assertLess(self.now, self.start_time + 600)

    def stage(self, argv):
        role, kind = self.calls[-1]
        if role == "builder":
            conflict = dict(GOOD_BUILD, status="red_conflict", blockers=["tests/test_shared.py"])
            return 0, json.dumps(ok(conflict)[1])
        task = Path(val(argv, "--task-file")).read_text()
        if "tests/test_shared.py" not in task:
            return 0, json.dumps(ok(WROTE)[1])
        self.attempts.append((kind, self.now))
        if len(self.attempts) > 1:
            raise KeyboardInterrupt
        return 3, json.dumps(dict(status="blocked", reason="quota", kind=kind,
                                  reset_at=self.now + 60, screen="You've hit your usage limit."))

    def test_conflict_waits_for_only_writer_and_resumes(self):
        self.update(90)
        settings = self.root / "settings"
        (settings / "role_test_writers.json").write_text(
            json.dumps(dict(key="role_test_writers", value="claude")))
        policy = json.loads((settings / "role_switch.json").read_text())
        policy["value"]["priority"] = dict(test_writers=["claude"])
        (settings / "role_switch.json").write_text(json.dumps(policy))
        self.start_time = self.now = int(time.time())
        self.attempts = []
        self.answer = self.stage
        with patch("time.time", side_effect=lambda: self.now):
            try:
                self.cli(self.tmp, flags=(), wait_for_quota=True)
            except KeyboardInterrupt:
                pass
        self.assertEqual([kind for kind, _ in self.attempts], ["claude", "claude"], self.calls)
        self.assertGreaterEqual(self.attempts[1][1] - self.attempts[0][1], 60)
