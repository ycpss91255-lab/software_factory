from contextlib import redirect_stderr
from io import StringIO

import _paths  # noqa: F401
import team_layout as layout
from test_lead_run import GOOD_ISSUE, FakeDrive, make, ok
from test_lead_run_retire_writers import Base, SlotDrive, val
from test_team_fills_sections import EXAMPLE, ROOT, TEAM, Issue


class ResearcherSlotTest(Base):
    def test_only_accepted_research_yields_space_to_second_writer(self):
        self.seed(["builder"])
        io = Issue(GOOD_ISSUE + EXAMPLE, [])
        drive = SlotDrive(self.fh, self.box)
        drive.on("research", *(ok(dict(status="done", summary=text, blockers=[], approvals=[]))
                               for text in (ROOT.replace("忽略", "可能忽略"), ROOT)))
        attempts = []
        writers = []

        def dispatch(argv):
            if "--research" in argv:
                if not attempts:
                    pane = layout.ensure_slot("i7", "researcher", self.box, research=True, run=self.fh)["pane_id"]
                    self.fh.add_agent(val(argv, "--name"), pane)
                attempts.append(self.table())
                return FakeDrive.__call__(drive, argv)
            result = drive(argv)
            if "test-writer" in val(argv, "--name"):
                writers.append(self.table())
            return result

        runner, _, _ = make(self.tmp, resolved=TEAM, branch_type="fix", io=io,
                            drive=dispatch, herdr_run=self.fh)
        result = runner.verify(7)
        first, retry = attempts
        self.assertEqual(first["slots"]["researcher"], retry["slots"]["researcher"])
        self.assertNotIn("researcher", retry.get("finished", []))
        self.assertIn(ROOT.strip(), io.records[0]["body"])
        full, after = writers
        self.assertCountEqual(full["slots"], ["lead", "researcher", "builder", "tester#2"])
        self.assertNotIn("blocker", result, result)
        self.assertEqual(full["finished"], ["researcher"])
        self.assertCountEqual(after["slots"], ["lead", "builder", "tester#2", "tester#3"])
        for key in ("lead", "builder", "tester#2"):
            self.assertEqual(full["slots"][key], after["slots"][key])

    def test_failed_research_mark_warns_and_continues_to_second_writer(self):
        io = Issue(GOOD_ISSUE + EXAMPLE, [])
        drive = SlotDrive(self.fh, self.box)
        drive.on("research", ok(dict(status="done", summary=ROOT, blockers=[], approvals=[])))
        errors = StringIO()
        warnings_before_writer = []

        def dispatch(argv):
            if "--research" in argv:
                pane = layout.ensure_slot("i7", "researcher", self.box, research=True, run=self.fh)["pane_id"]
                self.fh.add_agent(val(argv, "--name"), pane)
                self.fh.flaky["tab list"] = 1
                return FakeDrive.__call__(drive, argv)
            if "test-writer" in val(argv, "--name"):
                warnings_before_writer.append(errors.getvalue())
                self.fh.flaky.clear()
            return drive(argv)

        runner, _, _ = make(self.tmp, resolved=TEAM, branch_type="fix", io=io,
                            drive=dispatch, herdr_run=self.fh)
        with redirect_stderr(errors):
            result = runner.verify(7)
        self.assertNotIn("blocker", result, result)
        self.assertEqual(len(warnings_before_writer), 2)
        self.assertRegex(warnings_before_writer[0], "警告.*boom")
