import io
import os
import subprocess
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _paths
import coordinator
from init_helpers import state_file
from test_coordinator_stuck import APPROVAL, FakeHerdr, WORK, running


GH = """#!/usr/bin/env python3
import json
import sys

args = sys.argv[1:]
pr = dict(number=13, headRefOid="a"*40, headRefName="fix/7-x", body="Closes #7",
          state="open" if args[0] == "api" else "OPEN", head=dict(sha="a"*40, ref="fix/7-x"))
if args[0] == "auth" or args[:2] == ["api", "user"]:
    print("lead")
elif "-i" in args:
    print("HTTP/2 200 OK\\n")
    print(json.dumps([dict(number=7, updated_at="2026-12-23T12:00:00Z",
                           state="open", labels=[], comments=0)]))
elif "list" in args or any("/pulls?" in a for a in args):
    print(json.dumps([[pr]] if "--slurp" in args else [pr]))
elif "view" in args or any("/pulls/" in a for a in args):
    if "14" in args or any(a.endswith("/pulls/14") for a in args):
        pr.update(number=14, headRefName="fix/8-y", body="Closes #8")
        pr["head"]["ref"] = "fix/8-y"
    print(json.dumps(pr))
else:
    print("[]")
"""


class WatchSuiteTest(unittest.TestCase):
    def setUp(self):
        ws = Path(_paths.tmpdir())
        box = ws / ".box"
        box.mkdir(exist_ok=True)
        (box / "lead-7.state.json").write_text('{"branch":"fix/7-x"}')
        config = ws / "config.toml"
        config.write_text('[forge]\nrepo="o/r"\n[forge.accounts]\nlead="lead"\n')
        gh = ws / "gh"
        gh.write_text(GH)
        gh.chmod(0o755)
        self.enterContext(patch.dict(os.environ, PATH=str(ws) + os.pathsep + os.environ["PATH"]))
        state = state_file(str(ws))
        running().save(state)
        self.argv = ["watch", "--all", "--stuck", "--once", "--stuck-after", "review=420",
                     "--stuck-after", "lead=420", "--ws", str(ws), "--state", str(state),
                     "--config", str(config)]
        self.herdr = FakeHerdr({"i7-claude-lead": WORK, "i7-claude-review-final-r1": WORK})
        suite = ws / ".herdr-tracks/app/use/full_suite.py"
        suite.parent.mkdir(parents=True)
        suite.write_text("import time\ntime.sleep(60)\n")
        wt = ws / "worktree/7/x"
        wt.mkdir(parents=True)
        self.cmd = ["python3", "-I", str(suite), "--pr", "13", "--head", "a" * 40,
                    "--worktree", str(wt), "--config", str(config)]

    def start_suite(self, pr="13", head="a" * 40):
        cmd = self.cmd.copy()
        cmd[4], cmd[6] = pr, head
        proc = self.enterContext(subprocess.Popen(cmd))
        self.addCleanup(proc.terminate)
        self.start = time.time()
        return proc

    def watch(self, elapsed):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = coordinator.main(self.argv, run=self.herdr, now=self.start + elapsed)
        self.assertEqual(rc, 0)
        return out.getvalue()

    def test_running_suite_preserves_approval_alert(self):
        proc = self.start_suite()
        self.herdr.screens["i7-codex-builder"] = APPROVAL
        first = self.watch(0)
        self.assertIn("等待完整測試", first)
        self.assertNotIn("核准提示", first)
        self.assertNotIn("核准提示", self.watch(119))
        alert = self.watch(121)
        self.assertIsNone(proc.poll())
        self.assertIn("#7 疑似卡住（核准提示）", alert)

    def test_suite_over_timeout_preserves_approval_alert(self):
        proc = self.start_suite()
        self.herdr.screens["i7-codex-builder"] = APPROVAL
        self.watch(0)
        alert = self.watch(1805)
        self.assertIsNone(proc.poll())
        self.assertIn("#7 疑似卡住（核准提示）", alert)

    def test_suite_wait_repeats_after_300_seconds(self):
        proc = self.start_suite()
        times = (0, 30, 299, 300)
        notices = [t for t in times if "#7 等待完整測試" in self.watch(t)]
        self.assertIsNone(proc.poll())
        self.assertEqual(notices, [0, 300])

    def test_current_suite_waits_only_until_timeout(self):
        proc = self.start_suite()
        self.watch(0)
        waiting = self.watch(562)
        expired = self.watch(1805)
        self.assertIsNone(proc.poll())
        self.assertIn("#7 疑似卡住", expired)
        self.assertNotIn("疑似卡住", waiting)
        self.assertRegex(waiting, r"等待完整測試.*(?:56[1-3]|9\s*(?:分|m|:)\s*2[1-3])")

    def test_suite_started_by_lead_run_waits(self):
        self.cmd += ["--account", "final"]
        proc = self.start_suite()
        self.watch(0)
        waiting = self.watch(562)
        self.assertIsNone(proc.poll())
        self.assertNotIn("疑似卡住", waiting)
        self.assertIn("等待完整測試", waiting)

    def test_suite_over_timeout_notifies_with_default_limits(self):
        self.argv = [arg for arg in self.argv
                     if arg not in ("--stuck-after", "review=420", "lead=420")]
        proc = self.start_suite()
        self.watch(0)
        self.assertNotIn("疑似卡住", self.watch(1790))
        self.assertIn("#7 疑似卡住", self.watch(1805))
        self.assertIsNone(proc.poll())

    def test_waiting_ends_when_suite_exits(self):
        proc = self.start_suite()
        self.watch(0)
        self.assertIn("等待完整測試", self.watch(562))
        proc.terminate()
        proc.wait(timeout=5)
        self.assertNotIn("等待完整測試", self.watch(572))
        self.assertIn("#7 疑似卡住", self.watch(1000))

    def test_other_pr_cannot_hide_stall(self):
        proc = self.start_suite(pr="14")
        self.watch(0)
        self.assertIn("#7 疑似卡住", self.watch(562))
        self.assertIsNone(proc.poll())

    def test_old_head_cannot_hide_stall(self):
        proc = self.start_suite(head="b" * 40)
        self.watch(0)
        self.assertIn("#7 疑似卡住", self.watch(562))
        self.assertIsNone(proc.poll())

    def test_finished_suite_cannot_hide_stall(self):
        proc = self.start_suite()
        self.watch(0)
        proc.terminate()
        proc.wait(timeout=5)
        self.watch(10)
        self.assertIn("#7 疑似卡住", self.watch(572))
