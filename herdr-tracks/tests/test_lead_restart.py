import json
import subprocess
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase, Screens
from test_lead_run import GOOD_BUILD, ok

FORMAT = "交接格式退回，需要判斷由哪位審查者補交"
BEHIND = "分支落後 base，需要判斷如何同步"


def lead_decision(kind, number=1):
    return (f"結論：補件後續派。\nneeds_decision: {kind}\n依據：https://example.test/7\n\n"
            f"[decision:lead-{number:016x}]")


class DecisionScreens(Screens):
    def __init__(self, responses):
        super().__init__(responses)
        self.recorded = []

    def record(self, kind):
        body = lead_decision(kind, len(self.recorded) + 1)
        self.recorded.append(dict(author=dict(login="lead-acct"), body=body))

    def gh(self, args, env):
        raw = super().gh(args, env)
        if args[:2] != ["issue", "view"]:
            return raw
        issue = json.loads(raw)
        issue["comments"].extend(self.recorded)
        return json.dumps(issue)


class ScriptedScreens(DecisionScreens):
    def __init__(self, script, launches=()):
        super().__init__({})
        self.script = list(script)
        self.launches = list(launches)
        self.events = []
        self.labels = []

    def drive(self, argv):
        if argv[argv.index("--name") + 1].endswith("-builder") and self.script:
            step = self.script.pop(0)
            if step is KeyboardInterrupt:
                self.events.append("interrupt")
                raise KeyboardInterrupt
            self.events.append("stop")
            result = dict(GOOD_BUILD, status="stalled", pr="", summary=step, blockers=[step], needs_decision="none")
            return 0, json.dumps(ok(result)[1])
        return super().drive(argv)

    def gh(self, args, env):
        if args[:2] == ["issue", "edit"] and "--add-label" in args:
            self.labels.append(args[args.index("--add-label") + 1])
        return super().gh(args, env)

    def run(self, argv, **kw):
        if Path(argv[0]).name != "claude":
            return super().run(argv, **kw)
        self.events.append("lead")
        outcome = self.launches.pop(0) if self.launches else 0
        if not isinstance(outcome, int):
            raise outcome
        if outcome == 0:
            self.record("seam" if "needs_decision: seam" in argv[2] else "none")
        return subprocess.CompletedProcess(argv, outcome, "", "")


class ScriptedCase(ApprovalCase):
    def start(self, script, launches=()):
        self.screen = ScriptedScreens(script, launches)
        return _paths.tmpdir()

    def interrupted(self, tmp):
        try:
            self.cli(tmp)
        except KeyboardInterrupt:
            pass

    def escalated(self, tmp):
        rc, result = self.cli(tmp)
        self.assertIn(rc, (2, 3), result)
        self.assertFalse(self.screen.built)
        self.assertTrue(set(self.screen.labels) & {"needs-decision", "needs-coordinator", "needs-info",
                                                   "ready-for-human"}, self.screen.labels)
        return result


class LeadRestartTest(ScriptedCase):
    def test_same_cause_after_restart_escalates_without_second_lead(self):
        tmp = self.start([FORMAT, KeyboardInterrupt, FORMAT])
        self.interrupted(tmp)
        self.assertEqual(self.screen.events, ["stop", "lead", "interrupt"])
        result = self.escalated(tmp)
        self.assertEqual(self.screen.events, ["stop", "lead", "interrupt", "stop"], result)
