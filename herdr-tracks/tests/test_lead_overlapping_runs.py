import _paths
from test_lead_restart import FORMAT, ScriptedCase, ScriptedScreens


class OverlappingScreens(ScriptedScreens):
    def __init__(self, rerun):
        super().__init__([FORMAT])
        self.rerun = rerun
        self.reruns = 0

    def drive(self, argv):
        if argv[argv.index("--name") + 1].endswith("-builder") and not self.reruns:
            self.reruns += 1
            self.rerun()
            self.script = [FORMAT]
        return super().drive(argv)


class LeadOverlappingRunsTest(ScriptedCase):
    def test_overlapping_runs_stopped_by_one_cause_start_one_lead(self):
        tmp = _paths.tmpdir()
        self.screen = OverlappingScreens(lambda: self.cli(tmp))
        _, result = self.cli(tmp)
        self.assertEqual(self.screen.reruns, 1)
        self.assertEqual(self.screen.events.count("lead"), 1, (self.screen.events, result))
