import hashlib
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import _paths
import lead_run
import team_layout
import test_lead_local_decisions as local
import test_lead_run_retire_writers as layout
from test_red_by_tester_chain import WROTE

FIRST, SECOND = layout.WRITERS[:2]


class PaneReclaimTest(layout.Base):
    def save_result(self, argv):
        task = Path(layout.val(argv, "--task-file")).read_text(encoding="utf-8")
        schema = json.loads(Path(layout.val(argv, "--schema-file")).read_text(encoding="utf-8"))
        digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
        path = Path(self.box) / f"{layout.val(argv, '--name')}.{digest}.result.json"
        path.write_text(json.dumps(dict(WROTE, needs_decision="none")), encoding="utf-8")

    def fill(self, second, height):
        self.fh.agents = [a for a in self.fh.agents if "test-writer" not in a["name"]]
        self.seed((FIRST, SECOND))
        team_layout.save_table(self.box, 7, dict(self.table(), finished=[]))
        self.panes = {key: self.table()["slots"][key] for key in (FIRST, SECOND)}
        name = self.name_of(SECOND)
        if second == "missing":
            results = list(Path(self.box).glob(f"{name}.*.result.json"))
            self.assertTrue(results)
            for path in results:
                path.unlink()
        elif second != "done":
            next(a for a in self.fh.agents if a["name"] == name)["agent_status"] = second
        self.fh.h = height

    def run_full(self, second, height=54):
        self.setUp()
        case = local.LocalDecisionTest()
        case.setUp()
        case.tmp = self.tmp
        case.drive = layout.SlotDrive(self.fh, self.box)
        dispatch, make = case.dispatch, local.make
        self.events, self.live_at_retry = [], None

        def respond(argv):
            name = layout.val(argv, "--name")
            if "test-writer" in name:
                self.save_result(argv)
            if not name.endswith("-tester"):
                return dispatch(argv)
            if "tester" not in self.events:
                self.fill(second, height)
            else:
                self.live_at_retry = self.live()
            self.events.append("tester")
            self.assertLess(len(self.events), 6)
            response = dispatch(argv)
            if self.events == ["tester"]:
                self.assertIn("tester 未建立", response[1])
            return response

        def launch(argv, *args, **kwargs):
            self.assertEqual(argv[:2], ["claude", "-p"])
            self.events.append("lead")
            self.prompt = argv[2]
            return subprocess.CompletedProcess(argv, 1, "", "")

        case.dispatch = respond
        with patch("subprocess.run", launch), patch.object(lead_run.Runner, "autonomous", True), \
                patch.object(local, "make", lambda *a, **kw: make(*a, herdr_run=self.fh, clock=lambda: 100.0, **kw)):
            return case.run_issue()

    def test_still_full_after_one_retry_goes_to_lead(self):
        result = self.run_full("blocked", height=40)
        self.assertEqual(self.events, ["tester", "tester", "lead"], result)
        self.assertNotIn(self.panes[FIRST], self.live_at_retry)
        self.assertIn("tester 未建立", self.prompt)
        self.assertEqual(lead_run.exit_code(result["status"]), 2, result)

    def test_reclaims_only_idle_writers_with_results_and_completes_without_lead(self):
        for second in ("done", "missing", "working", "blocked"):
            with self.subTest(second=second):
                result = self.run_full(second)
                self.assertEqual(self.events, ["tester", "tester"], result)
                self.assertNotIn(self.panes[FIRST], self.live_at_retry)
                if second != "done":
                    self.assertIn(self.panes[SECOND], self.live_at_retry)
                self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
