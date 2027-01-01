import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import _paths
from test_lead_role_audit import LogCase


class LocalCase(LogCase):
    def setUp(self):
        super().setUp()
        (self.root / "weekly-quota.json").unlink()
        self.home = Path(self.tmp, "home")
        self.box = Path(self.tmp, "box")
        self.box.mkdir(exist_ok=True)
        self.bin = Path(self.tmp, "bin")
        self.bin.mkdir()
        for name in ("codex", "agy", "claude"):
            exe = self.bin / name
            exe.touch(mode=0o755)
        env = patch.dict(os.environ, HOME=str(self.home), PATH=str(self.bin))
        env.start()
        self.addCleanup(env.stop)
        self.enterContext(patch("roles._local_weekly", _paths.local_weekly))
        os.environ.pop("HERDR_TRACKS_WEEKLY_QUOTA_COMMAND", None)
        self.now = int(time.time())
        self.policy()

    def policy(self, **extra):
        value = dict(priority=dict(code_review=["codex", "agy", "claude"]),
                     reserve=dict(codex=10, agy=15, claude=5), **extra)
        (self.root / "settings/role_switch.json").write_text(json.dumps(dict(key="role_switch", value=value)))

    def codex(self, used, window=10080, reset=3600, age=0):
        file = self.home / ".codex/sessions/2026/12/31" / f"rollout-{age}.jsonl"
        file.parent.mkdir(parents=True, exist_ok=True)
        def event(percent):
            primary = dict(used_percent=percent, window_minutes=window, resets_at=self.now + reset)
            return json.dumps(dict(type="event_msg", payload=dict(type="token_count", rate_limits=dict(primary=primary))))
        file.write_text(event(1) + "\n" + event(used) + '\n{"payload":{}}\n')
        os.utime(file, (self.now - age,) * 2)

    def claude(self, used, reset=3600, age=0):
        file = self.home / ".cache/ccstatusline" / f"usage-{age}.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(self.now + reset, timezone.utc).isoformat()
        file.write_text(json.dumps(dict(weeklyUsage=used, weeklyResetAt=stamp)))
        os.utime(file, (self.now - age,) * 2)

    def exhausted(self, kind, reset=3600):
        (self.box / f"quota-{kind}.json").write_text(json.dumps(dict(kind=kind, reset_at=self.now + reset)))

    def reviewers(self):
        return [kind for role, kind in self.calls if role.startswith("review-") and role != "review-final"]


class LocalWeeklyTest(LocalCase):
    def test_latest_weekly_samples(self):
        self.codex(94)
        self.codex(5, age=600)
        self.claude(18)
        self.claude(99, age=600)
        self.completed(self.tmp)
        self.assertEqual(set(self.reviewers()), {"claude"})
        self.assertEqual(self.rows("code_review")[0]["quota"], dict(codex=6, claude=82, agy=None))

    def test_ignore_short_window_and_stale_cache(self):
        self.codex(99, window=300)
        self.claude(1, age=90000)
        self.completed(self.tmp)
        self.assertEqual(set(self.reviewers()), {"codex"})
        self.assertEqual(self.rows("code_review")[0]["quota"], dict(codex=None, claude=None, agy=None))

    def test_elapsed_reset_and_active_agy_block(self):
        self.codex(95)
        self.claude(100, reset=-600)
        self.exhausted("agy")
        self.completed(self.tmp)
        self.assertEqual(self.rows("code_review")[0]["quota"], dict(codex=5, claude=100, agy=0))

    def test_expired_agy_block_and_codex_reset(self):
        self.codex(100, reset=-600)
        self.exhausted("agy", -60)
        settings = self.root / "settings/role_switch.json"
        data = json.loads(settings.read_text())
        data["value"]["priority"] = dict(acceptance=["claude", "codex"])
        settings.write_text(json.dumps(data))
        self.completed(self.tmp)
        self.assertEqual(self.rows("acceptance")[0]["quota"], dict(codex=100, claude=None, agy=None))

    def test_box_overrides_fresh_claude(self):
        self.claude(1)
        self.exhausted("claude", 864000)
        self.cli(self.tmp)
        self.assertEqual(self.rows("code_review")[0]["quota"]["claude"], 0)
