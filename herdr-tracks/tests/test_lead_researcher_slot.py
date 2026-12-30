from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401
import team_layout as layout
from lead_io import TemporaryGhError
from test_lead_run import GOOD_ISSUE, FakeDrive, make, ok
from test_lead_run_retire_writers import Base, SlotDrive, val
from test_team_fills_sections import EXAMPLE, ROOT, TEAM, Issue


class ResearcherSlotTest(Base):
    def test_only_accepted_research_yields_space_before_first_writer(self):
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
        before, after = writers
        self.assertCountEqual(before["slots"], ["lead", "builder", "tester#2"])
        self.assertNotIn("blocker", result, result)
        self.assertEqual(before["finished"], [])
        self.assertCountEqual(after["slots"], ["lead", "builder", "tester#2", "tester#3"])
        for key in ("lead", "builder", "tester#2"):
            self.assertEqual(before["slots"][key], after["slots"][key])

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

    def test_research_table_write_error_warns_and_allows_second_writer(self):
        io = Issue(GOOD_ISSUE + EXAMPLE, [])
        drive = SlotDrive(self.fh, self.box)
        drive.on("research", ok(dict(status="done", summary=ROOT, blockers=[], approvals=[])))
        writers = []
        errors = StringIO()
        replace = os.replace
        failed = False

        def replace_once(src, dst, **kwargs):
            nonlocal failed
            if not failed and dst == layout.table_path(self.box, 7):
                slots = json.loads(Path(src).read_text(encoding="utf-8"))["slots"]
                if "researcher" in self.table()["slots"] and "researcher" not in slots:
                    failed = True
                    raise OSError("research table write failed")
            return replace(src, dst, **kwargs)

        def dispatch(argv):
            if "--research" in argv:
                pane = layout.ensure_slot("i7", "researcher", self.box, research=True, run=self.fh)["pane_id"]
                self.fh.add_agent(val(argv, "--name"), pane)
                return FakeDrive.__call__(drive, argv)
            response = drive(argv)
            if "test-writer" in val(argv, "--name"):
                writers.append(self.table()["slots"])
            return response

        runner, _, _ = make(self.tmp, resolved=TEAM, branch_type="fix", io=io,
                            drive=dispatch, herdr_run=self.fh)
        with redirect_stderr(errors), patch("os.replace", replace_once):
            result = runner.verify(7)
        self.assertRegex(errors.getvalue(), "警告.*research table write failed")
        self.assertNotIn("blocker", result, result)
        self.assertIn("tester#3", writers[1])

    def research_runner(self, io, answer, status="idle"):
        drive = SlotDrive(self.fh, self.box)
        drive.on("research", ok(dict(status="done", summary=answer, blockers=[], approvals=[])))

        def dispatch(argv):
            if "--research" not in argv:
                return drive(argv)
            if "researcher" not in self.table()["slots"]:
                pane = layout.ensure_slot("i7", "researcher", self.box, research=True, run=self.fh)["pane_id"]
                self.fh.add_agent(val(argv, "--name"), pane)
                self.fh.agents[-1]["agent_status"] = status
            return FakeDrive.__call__(drive, argv)

        return make(self.tmp, resolved=TEAM, branch_type="fix", io=io, drive=dispatch, herdr_run=self.fh)[0]

    def test_working_researcher_keeps_its_pane_after_research_is_accepted(self):
        self.seed(["builder"])
        result = self.research_runner(Issue(GOOD_ISSUE + EXAMPLE, []), ROOT, "working").verify(7)
        table = self.table()
        self.assertIn("tester#3 未建立", result.get("blocker", ""))
        self.assertCountEqual(table["slots"], ["lead", "researcher", "builder", "tester#2"])
        self.assertLessEqual(set(table["slots"].values()), self.live())
        self.assertEqual(table.get("finished"), ["researcher"])

    def test_incomplete_research_keeps_its_slot_until_a_rerun_is_accepted(self):
        self.seed(["builder"])
        io = Issue(GOOD_ISSUE + EXAMPLE, [])
        stopped = self.research_runner(io, "## 其他\n沒有提供指定段落。\n").verify(7)
        self.assertIn("補件仍缺資料", stopped.get("blocker", ""))
        self.assertFalse(io.records)
        self.assertIn("researcher", self.table()["slots"])
        self.assertNotIn("researcher", self.table().get("finished", []))
        result = self.research_runner(io, ROOT).verify(7)
        self.assertNotIn("blocker", result, result)
        self.assertNotIn("researcher", self.table()["slots"])

    def test_unconfirmed_supplement_keeps_research_slot_until_a_rerun_is_saved(self):
        self.seed(["builder"])
        io = Issue(GOOD_ISSUE + EXAMPLE, [])
        save = io.comment

        def save_as_outsider(issue, body):
            url = save(issue, body)
            io.records[-1]["author"] = "outsider"
            return url

        io.comment = save_as_outsider
        stopped = self.research_runner(io, ROOT).verify(7)
        self.assertIn("補件留言未通過檢查", stopped.get("blocker", ""))
        self.assertIn("researcher", self.table()["slots"])
        self.assertNotIn("researcher", self.table().get("finished", []))
        io.comment = save
        result = self.research_runner(io, ROOT).verify(7)
        self.assertNotIn("blocker", result, result)
        self.assertNotIn("researcher", self.table()["slots"])

    def test_saved_research_yields_its_slot_when_resumed_after_a_read_failure(self):
        self.seed(["builder"])
        io = Issue(GOOD_ISSUE + EXAMPLE, [])
        read = io.issue_comment_records

        def fail_once_after_save(issue):
            if io.records:
                io.issue_comment_records = read
                raise TemporaryGhError("read failed")
            return read(issue)

        io.issue_comment_records = fail_once_after_save
        with self.assertRaises(TemporaryGhError):
            self.research_runner(io, ROOT).verify(7)
        self.assertIn("researcher", self.table()["slots"])
        result = self.research_runner(io, ROOT).verify(7)
        self.assertEqual(sum(ROOT.strip() in record["body"] for record in io.records), 1)
        self.assertNotIn("blocker", result, result)
        self.assertNotIn("researcher", self.table()["slots"])
