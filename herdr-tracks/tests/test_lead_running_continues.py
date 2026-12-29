import json

import _paths
from test_approve_in_process import ApprovalCase
from test_lead_on_demand import JudgmentScreens


class WorkingScreens(JudgmentScreens):
    def __init__(self, role, times):
        super().__init__(0)
        self.role = role
        self.working = times

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        if name.endswith("-" + self.role) and self.working:
            self.working -= 1
            return 5, json.dumps(dict(status="running", agent_status="working"))
        return super().drive(argv)


class RunningContinuesTest(ApprovalCase):
    def test_working_agent_is_awaited_by_the_program_until_merge(self):
        self.screen = WorkingScreens("builder", 3)
        self.completed(_paths.tmpdir())
        self.assertEqual(self.screen.working, 0)
        self.assertEqual(self.screen.events, [])
