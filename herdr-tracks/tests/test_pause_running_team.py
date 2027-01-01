import io
import json
from contextlib import redirect_stdout
from functools import partial
from pathlib import Path
from unittest.mock import patch

import _paths
import coordinator
import resources
from init_helpers import complete_marker
from test_approve_in_process import ApprovalCase, Screens
from test_lead_run import ok
from test_red_by_tester_chain import WROTE
from test_swap_admission import sample


class PausingScreens(Screens):
    def __init__(self, role, pause):
        super().__init__({})
        self.target = role
        self.pause = pause
        self.roles = []

    def drive(self, argv):
        role = argv[argv.index("--name") + 1].split("-", 2)[2]
        self.roles.append(role)
        if role == self.target and self.pause:
            pause, self.pause = self.pause, None
            pause()
            return 5, json.dumps(dict(status="running", agent_status="working"))
        if role.startswith("test-writer"):
            return 0, json.dumps(ok(WROTE)[1])
        return super().drive(argv)


class PauseRunningTeam(ApprovalCase):
    def start(self, role):
        tmp = _paths.tmpdir()
        complete_marker(tmp)
        self.launched = []
        self.state = str(Path(tmp, "state.json"))
        self.command = "python3 -I lead_run.py --issue 7 --slug demo --base agent"
        table = coordinator.StatusTable()
        table.dispatched(7, 0, config=str(Path(tmp, "c.toml")), box=str(Path(tmp, "box")))
        table.rows[7]["lead_command"] = self.command
        table.save(self.state)
        self.screen = PausingScreens(role, lambda: self.coordinate("pause", "--reason", "資源不足"))
        return tmp

    def coordinate(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = coordinator.main([*args, "--issue", "7", "--state", self.state], run=self.screen,
                                  launcher=lambda *a, **kw: self.launched.append(kw["cmd"]))
        self.assertEqual(rc, 0, out.getvalue())

    def resume(self):
        self.coordinate("resume")
        self.assertEqual(self.launched, [self.command])

    def test_pause_during_swap_wait_defers_first_writer_until_resume(self):
        tmp = self.start(None)
        low = [173]

        def probe(config):
            if not low:
                return sample(4096, 820)
            self.screen.pause()
            return sample(4096, low.pop())

        timed = partial(resources.wait_until_admit, sleep=lambda seconds: None)
        with patch("resources.local_sample", probe), patch("resources.wait_until_admit", timed):
            self.cli(tmp, flags=())
        self.assertEqual(low, [])
        self.assertEqual(self.screen.roles, [])
        self.resume()
        self.cli(tmp, flags=())
        self.assertEqual(self.screen.roles[0], "test-writer")
        self.assertEqual(self.screen.roles.count("test-writer"), 1)

    def test_resume_continues_with_second_writer(self):
        tmp = self.start("test-writer")
        self.cli(tmp, flags=())
        with self.subTest(stage="pause"):
            self.assertEqual(self.screen.roles, ["test-writer", "test-writer"])
        before_resume = len(self.screen.roles)
        self.resume()
        self.cli(tmp, flags=())
        with self.subTest(stage="resume"):
            self.assertEqual(self.screen.roles.count("test-writer"), 2)
            self.assertEqual(self.screen.roles[before_resume:before_resume + 2], ["test-writer-r2", "builder"])

    def test_builder_finishes_before_stop_and_resume_starts_review(self):
        tmp = self.start("builder")
        self.cli(tmp)
        self.assertEqual(self.screen.roles, ["builder", "builder"])
        self.resume()
        self.completed(tmp)
        self.assertEqual(self.screen.roles.count("builder"), 2)
        self.assertIn("review-spec", self.screen.roles)
