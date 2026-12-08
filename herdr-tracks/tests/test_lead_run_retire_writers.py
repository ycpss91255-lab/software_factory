import json
import os
import unittest

import _paths  # noqa: F401
import round_restart as rr  # noqa: E402
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402
from test_lead_run import GOOD_BUILD, FakeDrive, finding, make, ok  # noqa: E402
from test_red_by_tester_chain import CHAIN, WROTE  # noqa: E402

WRONG = ok(dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=["test_a 的預期值與 issue 不符"]))
WRITERS = ("tester#2", "tester#3", "tester#4", "tester#5")


def val(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


class SlotDrive(FakeDrive):
    def __init__(self, fh, box, builder=None):
        super().__init__()
        self.fh, self.box = fh, box
        self.slots_at = {}
        self.on("test-writer", ok(WROTE))
        self.on("builder", *(builder or [ok(GOOD_BUILD)]))
        self.on("review-spec", ok(finding("spec")))
        self.on("review-standards", ok(finding("standards")))
        self.on("tester", ok(finding("tester")))

    def __call__(self, argv):
        name = val(argv, "--name")
        t = tl.load_table(self.box, 7)[0]
        self.slots_at.setdefault(name, sorted(t["slots"]) if t else [])
        res = super().__call__(argv)
        if res[0] != 0 or any(a["name"] == name for a in self.fh.agents):
            return res
        role = val(argv, "--role") or tl.role_of_agent(name)
        try:
            pane = tl.ensure_slot("i7", role, self.box, instance=int(val(argv, "--instance") or 1), run=self.fh,
                                  warn=lambda m: None)["pane_id"]
        except tl.TeamLayoutError as e:
            return 4, json.dumps({"status": "failed", "error": str(e)}, ensure_ascii=False)
        self.fh.add_agent(name, pane)
        return res


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.box = os.path.join(self.tmp, "box")
        self.fh = FakeHerdr(width=184, height=54)
        self.fh.add_agent("i7-claude-lead", tl.ensure_slot("i7", "lead", self.box, run=self.fh)["pane_id"])

    def runner(self, builder=None):
        self.drive = SlotDrive(self.fh, self.box, builder)
        r, _, _ = make(self.tmp, drive=self.drive, resolved=CHAIN, herdr_run=self.fh, clock=lambda: 100.0)
        return r

    def table(self):
        return tl.load_table(self.box, 7)[0]

    def live(self):
        tid = next(iter(self.fh.tabs))
        return set(self.fh._leaves(self.fh.tabs[tid]["root"]))

    def seed(self, keys):
        for k in keys:
            role, inst = tl.split_key(k)
            pane = tl.ensure_slot("i7", role, self.box, instance=inst, run=self.fh, warn=lambda m: None)["pane_id"]
            self.fh.add_agent(self.name_of(k), pane)

    @staticmethod
    def name_of(k):
        writers = {"tester#2": "i7-codex-test-writer", "tester#3": "i7-claude-test-writer-r2",
                   "tester#4": "i7-codex-test-writer-r3", "tester#5": "i7-claude-test-writer-r4"}
        return writers.get(k) or {"builder": "i7-codex-builder", "reviewer-spec": "i7-claude-review-spec",
                                  "reviewer-standards": "i7-claude-review-standards", "tester": "i7-claude-tester"}[k]

    def log(self):
        p = tl.log_path(self.box, 7)
        return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


class FreshChainTest(Base):
    def test_pilot_a_tests_wrong_twice_on_184x54_still_starts_reviewer_standards(self):
        r = self.runner([WRONG, ok(GOOD_BUILD)])
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        self.assertIn("i7-claude-review-standards", self.drive.slots_at)
        self.assertFalse(set(WRITERS) & set(self.table()["slots"]))

    def test_writers_are_retired_before_the_builder_starts(self):
        r = self.runner()
        r.verify(7)
        self.assertEqual(self.drive.slots_at["i7-codex-builder"], ["lead"])
        self.assertNotIn("i7-codex-test-writer", {a["name"] for a in self.fh.agents if a["pane_id"] in self.live()})

    def test_builder_and_lead_are_not_retired(self):
        r = self.runner([WRONG, ok(GOOD_BUILD)])
        r.verify(7)
        t = self.table()
        builder = next(a for a in self.fh.agents if a["name"] == "i7-codex-builder")
        self.assertEqual(t["slots"]["builder"], builder["pane_id"])
        self.assertIn(t["slots"]["lead"], self.live())

    def test_result_and_state_files_are_kept(self):
        r = self.runner()
        r.verify(7)
        self.assertEqual(rr.read_state(self.box, 7).get("writers_done"), 1)
        self.assertTrue(os.path.exists(os.path.join(self.box, "i7-codex-test-writer.task.md")))


class ResumeTest(Base):
    def test_pilot_a_rerun_retires_leftover_writers_before_reviewer_standards(self):
        self.seed(("tester#2", "tester#3", "builder", "tester#4", "tester#5", "reviewer-spec"))
        rr.update_state(self.box, 7, writer_cycle=2, writers_done=2)
        r = self.runner()
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        self.assertIn("i7-claude-review-standards", self.drive.slots_at)
        self.assertFalse(set(WRITERS) & set(self.table()["slots"]))
        self.assertFalse(set(WRITERS) & set(self.drive.slots_at["i7-codex-builder"]))

    def test_pilot_b_rerun_retires_cycle_one_writers_before_the_next_writer(self):
        self.seed(("tester#2", "tester#3", "builder", "reviewer-spec", "reviewer-standards", "tester"))
        rr.update_state(self.box, 7, writer_cycle=2, writers_done=1)
        r = self.runner()
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        self.assertIn("i7-codex-test-writer-r3", self.drive.slots_at)
        self.assertNotIn("tester#2", self.drive.slots_at["i7-codex-test-writer-r3"])
        self.assertNotIn("tester#3", self.drive.slots_at["i7-codex-test-writer-r3"])

    def test_pilot_b_rerun_with_a_pending_fix_retires_finished_writers_before_the_builder(self):
        self.seed(("tester#2", "tester#3", "builder", "reviewer-spec", "reviewer-standards", "tester"))
        rounds = {"1": {"pr": 12, "head": "abc", "verdict": {"review": "return", "feedback": "補相鄰字串字面值"},
                        "fix": {"feedback": "補相鄰字串字面值", "done": False}}}
        rr.update_state(self.box, 7, writer_cycle=2, writers_done=1, rounds=rounds)
        r = self.runner()
        r.ctx.update(pr=12, built=True, round=1)
        r.verify(7)
        self.assertIn("i7-codex-builder", self.drive.slots_at)
        self.assertNotIn("tester#2", self.drive.slots_at["i7-codex-builder"])
        self.assertNotIn("tester#3", self.drive.slots_at["i7-codex-builder"])
        self.assertIn("reviewer-spec", self.drive.slots_at["i7-codex-builder"])

    def test_bypass_blocked_writer_is_not_closed_and_is_logged(self):
        self.seed(("tester#2", "tester#3"))
        pane = self.table()["slots"]["tester#2"]
        next(a for a in self.fh.agents if a["pane_id"] == pane)["agent_status"] = "blocked"
        rr.update_state(self.box, 7, writer_cycle=1, writers_done=1)
        r = self.runner()
        r.verify(7)
        self.assertIn(pane, self.live())
        self.assertIn("tester#2", self.log())
        self.assertIn("blocked", self.log())
        self.assertNotIn("tester#3", self.table()["slots"])


if __name__ == "__main__":
    unittest.main()
