import json
import subprocess
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase
from test_lead_restart import DecisionScreens
from test_lead_run import GOOD_BUILD, ok


class JudgmentScreens(DecisionScreens):
    def __init__(self, stops):
        super().__init__({})
        self.stops = stops
        self.events = []
        self.launch = lambda: 0

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        if name.endswith("-builder") and self.stops:
            self.events.append("stop")
            self.stops -= 1
            reason = "交接格式退回，需要判斷由哪位審查者補交"
            result = dict(GOOD_BUILD, status="stalled", pr="", summary=reason, blockers=[reason], needs_decision="none")
            return 0, json.dumps(ok(result)[1])
        return super().drive(argv)

    def run(self, argv, **kw):
        if Path(argv[0]).name == "claude":
            self.events.append("lead")
            if self.events.count("lead") > 1:
                raise AssertionError("同一原因重複啟動")
            outcome = self.launch()
            if outcome == 0:
                self.record("none")
            return subprocess.CompletedProcess(argv, outcome, "", "")
        return super().run(argv, **kw)


class LeadOnDemandTest(ApprovalCase):
    def prepare(self, stops):
        tmp = _paths.tmpdir()
        self.screen = JudgmentScreens(stops)
        return tmp

    def test_lead_runs_only_for_unresolved_local_judgment(self):
        with self.subTest("正常合併"):
            tmp = self.prepare(0)
            self.completed(tmp)
            self.assertEqual(self.screen.events, [])
        with self.subTest("處理後接續"):
            tmp = self.prepare(1)
            rc, result = self.cli(tmp)
            self.assertEqual(self.screen.events, ["stop", "lead"], result)
            self.assertEqual(rc, 0, result)
            self.assertTrue(self.screen.reviewed)
        with self.subTest("相同原因再次停下"):
            tmp = self.prepare(2)
            rc, result = self.cli(tmp)
            self.assertEqual(self.screen.events, ["stop", "lead", "stop"], result)
            self.assertNotEqual(rc, 0)
        with self.subTest("啟動失敗"):
            tmp = self.prepare(1)
            self.screen.launch = lambda: 127
            rc, result = self.cli(tmp)
            self.assertEqual(self.screen.events, ["stop", "lead"], result)
            self.assertNotEqual(rc, 0)
            self.assertFalse(self.screen.built)
        with self.subTest("舊隊伍中斷後以相同指令接續"):
            tmp = self.prepare(0)
            self.screen.add_agent("i7-claude-lead", self.screen.add_tab("i7")[1])
            drive = self.screen.drive
            interruptions = []

            def interrupted(argv):
                if argv[argv.index("--name") + 1].endswith("-builder"):
                    interruptions.append("builder")
                    raise KeyboardInterrupt
                return drive(argv)

            self.screen.drive = interrupted
            try:
                self.cli(tmp)
            except KeyboardInterrupt:
                pass
            self.screen.drive = drive
            self.assertEqual(interruptions, ["builder"])
            self.completed(tmp)
            self.assertEqual(self.screen.events, [])
        with self.subTest("判斷期間重跑"):
            tmp = self.prepare(1)
            concurrent = []

            def during_lead():
                concurrent.append(self.cli(tmp)[0])
                self.assertFalse(self.screen.built)
                return 0

            self.screen.launch = during_lead
            rc, result = self.cli(tmp)
            self.assertEqual(self.screen.events, ["stop", "lead"], result)
            self.assertEqual(len(concurrent), 1)
            self.assertEqual(rc, 0, result)
