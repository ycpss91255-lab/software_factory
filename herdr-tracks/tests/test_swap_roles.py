import io
import json
from contextlib import redirect_stdout
from functools import partial
from pathlib import Path
from unittest.mock import patch

import _paths
import lead_run
import resources
from init_helpers import complete_marker
from test_approve_in_process import ApprovalCase, Screens
from test_lead_run import ok
from test_red_by_tester_chain import WROTE
from test_session_message import BASE_CFG
from test_swap_admission import sample


class SwapRolesTest(ApprovalCase):
    def setUp(self):
        self.screen = Screens({})
        self.events = []
        self.free = 173
        self.elapsed = 0
        drive = self.screen.drive

        def record(argv):
            role = argv[argv.index("--name") + 1].split("-", 2)[2]
            if role.startswith("test-writer"):
                self.events.append(role)
                blocked = dict(WROTE, status="blocked_real", blockers=["已啟動"], red_commits=[])
                return 0, json.dumps(ok(blocked)[1])
            if role != "builder":
                self.events.append(role)
                self.free = 173
            return drive(argv)

        self.screen.drive = record
        self.enterContext(patch("resources.local_sample", self.probe))
        timed = partial(resources.wait_until_admit, sleep=self.sleep, clock=lambda: self.elapsed)
        self.enterContext(patch("resources.wait_until_admit", timed))

    def probe(self, cfg):
        self.events.append(self.free)
        return dict(sample(4096, self.free), cpu_busy_pct=99, recommended_parallel=0)

    def sleep(self, seconds):
        self.assertGreater(seconds, 0)
        self.elapsed += seconds
        self.events.append("wait")
        self.free = 820

    def test_each_role_waits_for_swap_before_start(self):
        self.completed(_paths.tmpdir())
        roles = ("review-spec", "review-standards", "tester", "review-final")
        self.assertCountEqual([e for e in self.events if e in roles], roles)
        for role in roles:
            index = self.events.index(role)
            self.assertEqual(self.events[max(0, index - 3):index], [173, "wait", 820], self.events)

    def test_timeout_reports_swap_without_starting_writer(self):
        tmp = Path(_paths.tmpdir())
        ws, home, config = tmp / "p_ws", tmp / "home", tmp / "c.toml"
        self.screen.repo = f"o/r-{tmp.name}"
        settings = BASE_CFG % 'code_review="codex"\n[workspace]\ndefault_branch="agent"\n'
        config.write_text(settings.replace('repo="o/r"', f'repo="{self.screen.repo}"')
                          + "[resources]\nswap_free_low_mb=947\n")
        complete_marker(str(ws), home=str(home))
        out = io.StringIO()
        with patch("subprocess.run", self.screen.run), patch("time.sleep", self.wait), redirect_stdout(out):
            rc = lead_run.main(["--config", str(config), "--issue", "7", "--slug", "demo",
                                "--ws", str(ws), "--cwd", str(tmp), "--box", str(tmp / "box")], home=str(home))
        self.assertFalse(any(str(e).startswith("test-writer") for e in self.events), self.events)
        self.assertNotEqual(rc, 0)
        self.assertGreater(self.elapsed, 0)
        detail = out.getvalue() + "\n".join(self.screen.comments)
        self.assertIn("820", detail)
        self.assertIn("947", detail)

    def test_busy_cpu_allows_start_and_low_swap_does_not_interrupt_poll(self):
        drive = self.screen.drive
        self.free = 820

        def running(argv):
            name = argv[argv.index("--name") + 1]
            if name.endswith("-tester") and "running" not in self.events:
                self.events.append("running")
                self.free = 173
                return 5, json.dumps(dict(status="running", agent_status="working"))
            result = drive(argv)
            self.free = 820
            return result

        self.screen.drive = running
        self.completed(_paths.tmpdir())
        start = self.events.index("running")
        self.assertEqual(self.events[start - 1:start + 2], [820, "running", "tester"], self.events)
        self.assertNotIn("wait", self.events)
