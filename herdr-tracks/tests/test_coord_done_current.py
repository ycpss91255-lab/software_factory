import io as _io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import _paths  # noqa: F401
import coordinator  # noqa: E402
import forge_state  # noqa: E402
from init_helpers import state_file  # noqa: E402
from test_forge_source import LEAD, FakeHerdr, _block, comment, lead_agent, running, snap  # noqa: E402

OLD, NEW = "feat/7-demo", "feat/7-demo-r2"
HEADS = {409: OLD, 430: NEW}


def classify(s, current_branch=None, state="CLOSED"):
    return forge_state.classify(s, 7, {LEAD}, pr_state=lambda pr: state, pr_head=HEADS.get,
                                current_branch=current_branch)


class ClassifyTest(unittest.TestCase):
    def test_final_for_an_older_round_pr_is_not_done(self):
        s = snap("OPEN", comments=[comment(1, block=_block(pr=409))])
        self.assertIsNone(classify(s, NEW)["kind"])

    def test_final_for_the_current_round_pr_is_done(self):
        s = snap("OPEN", comments=[comment(1, block=_block(pr=409)), comment(2, block=_block(pr=430))])
        self.assertEqual(classify(s, NEW, state="MERGED")["kind"], "done")

    def test_without_a_current_branch_the_old_rule_holds(self):
        s = snap("OPEN", comments=[comment(1, block=_block(pr=409))])
        self.assertEqual(classify(s)["kind"], "done")

    def test_final_without_pr_still_counts(self):
        s = snap("OPEN", comments=[comment(1, block=_block(pr=None))])
        self.assertEqual(classify(s, NEW)["kind"], "done")

    def test_closed_issue_is_done_regardless(self):
        s = snap("CLOSED", comments=[comment(1, block=_block(pr=409))])
        self.assertEqual(classify(s, NEW)["kind"], "done")


class HeadGh:
    def __init__(self, issue):
        self.issue, self.calls = issue, []

    def __call__(self, *args):
        self.calls.append(list(args))
        if list(args[:2]) == ["issue", "view"]:
            return json.dumps(self.issue)
        if list(args[:2]) == ["pr", "view"]:
            n = int(args[2])
            return json.dumps({"state": "CLOSED", "headRefName": HEADS[n]})
        raise AssertionError(args)


class ReaderTest(unittest.TestCase):
    def test_reader_checks_the_pr_head_against_the_current_branch(self):
        gh = HeadGh(snap("OPEN", comments=[comment(1, block=_block(pr=409))]))
        f = forge_state.GitHubForge("o/r", gh, {LEAD})
        self.assertIsNone(f.status(7, current_branch=NEW)["kind"])
        self.assertEqual(f.status(7)["kind"], "done")


class RefreshTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.box = d.name

    def seed(self, branch):
        with open(os.path.join(self.box, "lead-7.state.json"), "w", encoding="utf-8") as f:
            json.dump({"branch": branch}, f)

    def forge(self):
        seen = []

        def f(n, **kw):
            seen.append(kw.get("current_branch"))
            done = kw.get("current_branch") != NEW
            return {"kind": "done" if done else None, "handoff_url": None, "pr": 409, "pr_state": "CLOSED"}
        return f, seen

    def test_refresh_passes_the_branch_from_the_lead_state(self):
        self.seed(NEW)
        f, seen = self.forge()
        t = running()
        coordinator.refresh(7, FakeHerdr([lead_agent("working")]), None, t, 200, forge=f, box=self.box)
        self.assertEqual(seen, [NEW])
        self.assertNotEqual(t.rows[7]["state"], "完成")

    def test_no_state_keeps_the_plain_call(self):
        calls = []
        t = running()
        coordinator.refresh(7, FakeHerdr([lead_agent()]), None, t, 200,
                            forge=lambda n: calls.append(n) or {"kind": "done", "handoff_url": None, "pr": 12, "pr_state": None},
                            box=self.box)
        self.assertEqual(calls, [7])
        self.assertEqual(t.rows[7]["state"], "完成")

    def test_status_refresh_does_not_close_the_new_round(self):
        self.seed(NEW)
        state = state_file(self.box)
        running().save(state)
        f, seen = self.forge()
        h = FakeHerdr([lead_agent("working")], [{"tab_id": "t1", "label": "i7"}])
        with redirect_stdout(_io.StringIO()), redirect_stderr(_io.StringIO()):
            coordinator.main(["status", "--state", state, "--refresh", "--box", self.box], run=h, now=500, forge=f)
        self.assertIn(NEW, seen)
        self.assertNotIn(["tab", "close", "t1"], h.calls)


class DispatchedAtTest(unittest.TestCase):
    def test_classify_reports_when_the_final_report_was_posted(self):
        s = snap("OPEN", comments=[comment(1, block=_block(pr=None))])
        self.assertEqual(classify(s)["final_at"], 1796083200.0)

    def done(self, at):
        return lambda n: {"kind": "done", "handoff_url": None, "pr": 409, "pr_state": "CLOSED", "final_at": at}

    def test_final_report_older_than_the_dispatch_is_not_done(self):
        t = running()
        t.rows[7]["dispatched_at"] = 2000
        coordinator.refresh(7, FakeHerdr([lead_agent("working")]), None, t, 2100, forge=self.done(1000))
        self.assertNotEqual(t.rows[7]["state"], "完成")

    def test_final_report_newer_than_the_dispatch_is_done(self):
        t = running()
        t.rows[7]["dispatched_at"] = 2000
        coordinator.refresh(7, FakeHerdr([lead_agent()]), None, t, 3100, forge=self.done(3000))
        self.assertEqual(t.rows[7]["state"], "完成")

    def test_status_refresh_keeps_a_freshly_dispatched_team(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        state = state_file(d.name)
        t = running()
        t.rows[7]["dispatched_at"] = 2000
        t.save(state)
        h = FakeHerdr([lead_agent("working")], [{"tab_id": "t1", "label": "i7"}])
        with redirect_stdout(_io.StringIO()), redirect_stderr(_io.StringIO()):
            coordinator.main(["status", "--state", state, "--refresh"], run=h, now=2100, forge=self.done(1000))
        self.assertNotIn(["tab", "close", "t1"], h.calls)


class RedispatchTest(unittest.TestCase):
    def test_redispatch_after_done_restarts_the_clock_and_forgets_the_old_close(self):
        t = running()
        t._set(7, "完成", 500)
        t.on_closed(7, 600, ["tab t1"], [])
        t.dispatched(7, 2000)
        self.assertEqual(t.rows[7]["dispatched_at"], 2000)
        self.assertNotIn("closed", t.rows[7])

    def test_repeated_dispatch_of_a_live_row_keeps_the_first_time(self):
        t = running()
        t.dispatched(7, 2000)
        self.assertEqual(t.rows[7]["dispatched_at"], 100)

    def test_new_round_done_after_redispatch_closes_the_team(self):
        t = running()
        t._set(7, "完成", 500)
        t.on_closed(7, 600, ["tab t1"], [])
        t.dispatched(7, 2000)
        coordinator.refresh(7, FakeHerdr([lead_agent()]), None, t, 3100,
                            forge=lambda n: {"kind": "done", "handoff_url": None, "pr": 430, "pr_state": "MERGED", "final_at": 3000})
        h = FakeHerdr([lead_agent()], [{"tab_id": "t1", "label": "i7"}])
        self.assertIsNotNone(coordinator.close_and_record(7, h, None, t, 3200))
        self.assertIn(["tab", "close", "t1"], h.calls)


if __name__ == "__main__":
    unittest.main()
