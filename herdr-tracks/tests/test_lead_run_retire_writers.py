import hashlib
import json
from pathlib import Path
import os
import unittest

import _paths  # noqa: F401
import round_restart as rr  # noqa: E402
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402
from test_lead_run import GOOD_BUILD, FakeDrive, FakeIO, finding, make, ok  # noqa: E402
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
        self.finished_at_start = {}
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
        self.finished_at_start[name] = list(tl.load_table(self.box, 7)[0].get("finished") or [])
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

    def assert_review_positions(self):
        slots = self.table()["slots"]
        rects = self.fh.rects(next(iter(self.fh.tabs)))[0]
        for key, pane in slots.items():
            expected = 0 if key in ("lead", "reviewer-spec", "reviewer-standards") else 92
            self.assertEqual(rects[pane]["x"], expected, key)
            self.assertGreaterEqual(rects[pane]["height"], 16, key)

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
        self.fh.h = 80
        self.seed(("tester#2", "tester#3", "builder", "tester#4", "tester#5", "reviewer-spec"))
        self.assert_review_positions()
        rr.update_state(self.box, 7, writer_cycle=2, writers_done=2)
        r = self.runner()
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        self.assertIn("i7-claude-review-standards", self.drive.slots_at)
        self.assertFalse(set(WRITERS) & set(self.table()["slots"]))
        self.assertFalse(set(WRITERS) & set(self.drive.slots_at["i7-codex-builder"]))

    def test_pilot_b_rerun_retires_cycle_one_writers_before_the_next_writer(self):
        self.fh.h = 64
        self.seed(("tester#2", "tester#3", "builder", "reviewer-spec", "reviewer-standards", "tester"))
        self.assert_review_positions()
        rr.update_state(self.box, 7, writer_cycle=2, writers_done=1)
        r = self.runner()
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        self.assertIn("i7-codex-test-writer-r3", self.drive.slots_at)
        self.assertNotIn("tester#2", self.drive.slots_at["i7-codex-test-writer-r3"])
        self.assertNotIn("tester#3", self.drive.slots_at["i7-codex-test-writer-r3"])

    def test_pilot_b_rerun_with_a_pending_fix_retires_finished_writers_before_the_builder(self):
        self.fh.h = 64
        self.seed(("tester#2", "tester#3", "builder", "reviewer-spec", "reviewer-standards", "tester"))
        self.assert_review_positions()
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



REVIEW = ("tester", "reviewer-spec", "reviewer-standards", "reviewer-final")
REVIEW_R = {"tester": "i7-claude-tester-r{r}", "reviewer-spec": "i7-codex-review-spec-r{r}",
            "reviewer-standards": "i7-codex-review-standards-r{r}", "reviewer-final": "i7-claude-review-final-r{r}"}
AXIS_OF = {"tester": "tester", "reviewer-spec": "spec", "reviewer-standards": "standards", "reviewer-final": "final"}


class ReviewPanesTest(Base):
    def seed_round(self, keys, rnd):
        names = {}
        for k in keys:
            role, inst = tl.split_key(k)
            pane = tl.ensure_slot("i7", role, self.box, instance=inst, run=self.fh, warn=lambda m: None)["pane_id"]
            name = REVIEW_R[k].format(r=rnd) if k in REVIEW_R else self.name_of(k) if k in ("builder",) else \
                {"tester#4": "i7-codex-test-writer-r3", "tester#6": "i7-codex-test-writer-r5"}[k]
            self.fh.add_agent(name, pane)
            names[k] = name
        return names

    def pending_round(self, rnd, names):
        agents = {AXIS_OF[k]: {"id": f"{AXIS_OF[k]}-r{rnd}", "name": names[k]} for k in REVIEW}
        return {str(rnd): {"pr": 12, "head": "abc", "restarted": True, "agents": agents,
                           "verdict": {"review": "return", "feedback": "補邊界案例"},
                           "fix": {"feedback": "補邊界案例", "done": False}}}

    def retired_log(self, keys):
        for k in keys:
            self.assertIn(f"收掉已完成的 {k}（", self.log(), k)

    def keeps_lead_and_builder(self, before):
        for k in ("lead", "builder"):
            self.assertEqual(self.table()["slots"][k], before[k])
            self.assertIn(before[k], self.live())

    def test_pilot_c_184x64_rerun_creates_both_cycle_three_writers(self):
        self.fh.h = 64
        names = self.seed_round(("builder",) + REVIEW + ("tester#6",), 2)
        self.assert_review_positions()
        self.assertEqual(self.table()["column"],
                         ["builder", "tester", "reviewer-spec", "reviewer-standards", "reviewer-final", "tester#6"])
        before = dict(self.table()["slots"])
        rr.update_state(self.box, 7, writer_cycle=3, writers_done=2, rounds=self.pending_round(2, names))
        r = self.runner()
        r.ctx.update(pr=12, built=True, round=2)
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        self.assertIn("i7-claude-test-writer-r6", self.drive.slots_at)
        self.assertNotIn("未建立", self.log())
        self.retired_log(REVIEW)
        self.keeps_lead_and_builder(before)

    def test_fix_round_tests_wrong_retires_last_review_before_the_new_writers(self):
        names = self.seed_round(("builder",) + REVIEW, 1)
        before = dict(self.table()["slots"])
        rr.update_state(self.box, 7, writer_cycle=1, writers_done=1, rounds=self.pending_round(1, names))
        r = self.runner([WRONG, ok(GOOD_BUILD)])
        r.ctx.update(pr=12, built=True, round=1)
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        for w in ("i7-codex-test-writer-r3", "i7-claude-test-writer-r4"):
            self.assertIn(w, self.drive.slots_at)
        self.assertNotIn("未建立", self.log())
        self.retired_log(REVIEW)
        self.keeps_lead_and_builder(before)

    def test_bypass_blocked_reviewer_is_not_closed_and_is_logged(self):
        self.fh.h = 64
        names = self.seed_round(("builder",) + REVIEW + ("tester#6",), 2)
        self.assert_review_positions()
        pane = self.table()["slots"]["reviewer-spec"]
        next(a for a in self.fh.agents if a["pane_id"] == pane)["agent_status"] = "blocked"
        rr.update_state(self.box, 7, writer_cycle=3, writers_done=2, rounds=self.pending_round(2, names))
        r = self.runner()
        r.ctx.update(pr=12, built=True, round=2)
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        self.assertIn("i7-claude-test-writer-r6", self.drive.slots_at)
        self.assertIn(f"reviewer-spec（pane {pane}）已完成但 agent 狀態為 blocked", self.log())
        self.assertNotIn("收掉已完成的 reviewer-spec（", self.log())
        self.retired_log(("tester", "reviewer-standards", "reviewer-final"))


    def test_next_round_reviewers_are_not_inherited_as_finished(self):
        keys = ("tester", "reviewer-spec", "reviewer-standards")
        names = self.seed_round(("builder",) + keys, 1)
        rounds = self.pending_round(1, dict(names, **{"reviewer-final": "i7-claude-review-final"}))
        del rounds["1"]["agents"]["final"]
        rr.update_state(self.box, 7, writer_cycle=1, writers_done=1, rounds=rounds)
        r = self.runner([WRONG, ok(GOOD_BUILD)])
        r.ctx.update(pr=12, built=True, round=1)
        res = r.verify(7)
        self.assertNotIn("blocker", res, res)
        self.assertIn("i7-claude-review-spec-r2", {a["name"] for a in self.fh.agents})
        for key in keys:
            started = self.drive.finished_at_start[r.reviewer_name(AXIS_OF[key], 2)]
            self.assertNotIn(key, started, started)


class RetryIO(FakeIO):
    def issue_comments(self, issue):
        return []

    def pr_state(self, issue):
        return None

    def ignored_on_branch(self, issue):
        return self.ignore_prs if self.branch == "feat/7-demo" else set()


class RejectedResultDrive(SlotDrive):
    def __call__(self, argv):
        response = super().__call__(argv)
        name = val(argv, "--name")
        if not name.endswith("-tester-r2"):
            return response
        task = Path(val(argv, "--task-file")).read_text(encoding="utf-8")
        schema = json.loads(Path(val(argv, "--schema-file")).read_text(encoding="utf-8"))
        digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
        path = Path(self.box) / f"{name}.{digest}.result.json"
        path.write_text("{", encoding="utf-8")
        old = Path(self.box) / f"{name.removesuffix('-r2')}.0123456789abcdef.result.json"
        old.write_text(json.dumps(finding("tester")), encoding="utf-8")
        return 4, json.dumps({"error": "結果檔不是合法 JSON"})


class OldTesterDrive(SlotDrive):
    def __call__(self, argv):
        response = super().__call__(argv)
        for agent in self.fh.agents:
            if agent["name"].endswith("-tester"):
                agent["started_at"] = 1.0
        return response


class FinishedResultsTest(Base):
    def retry(self, ignore=False, final=False, drive=SlotDrive):
        resolved = dict(CHAIN, accounts=dict(CHAIN["accounts"], final_reviewer="fin")) if final else CHAIN
        self.drive = drive(self.fh, self.box)
        self.drive.on("review-final", ok(dict(verdict="pass", summary="通過", fixes=[])))
        r, _, _ = make(self.tmp, drive=self.drive, resolved=resolved, herdr_run=self.fh, io=RetryIO(),
                       ignore_prs=[12] if ignore else [], clock=lambda: 100.0)
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertEqual(r.branch, "feat/7-demo-r2" if ignore else "feat/7-demo")
        return r

    def complete(self, final=False):
        result = self.retry(final=final).verify(7)
        self.assertNotIn("blocker", result, result)
        self.assertTrue(set(REVIEW if final else REVIEW[:3]) <= self.table()["slots"].keys())

    def test_ignore_pr_makes_room_for_second_writer(self):
        self.complete()
        before = self.table()["slots"]
        r = self.retry(ignore=True)
        self.drive.on("builder", (4, {"error": "停止在下一輪審查前"}))
        result = r.verify(7)
        self.assertIn("i7-claude-test-writer-r2", self.drive.finished_at_start, result)
        slots = self.table()["slots"]
        self.assertNotIn("tester", slots)
        for role in ("builder", "lead"):
            self.assertEqual(slots[role], before[role])

    def test_same_branch_saved_results_marked_once_before_more_writers(self):
        self.complete(final=True)
        rr.update_state(self.box, 7, writer_cycle=2)
        r = self.retry(final=True)
        self.assertCountEqual(self.table().get("finished", []), REVIEW)
        self.drive.on("builder", (4, {"error": "停止在下一輪審查前"}))
        result = r.verify(7)
        self.assertIn("i7-codex-test-writer-r3", self.drive.finished_at_start, result)
        self.assertIn("i7-claude-test-writer-r4", self.drive.finished_at_start, result)

    def test_invalid_current_result_and_old_result_leave_tester_unfinished(self):
        runner = self.retry(drive=RejectedResultDrive)
        runner.ctx.update(round=1)
        result = runner.verify(7)
        self.assertIn("不是合法 JSON", result.get("blocker", ""))
        self.retry()
        self.assertIn("tester", self.table()["slots"])
        self.assertCountEqual(self.table().get("finished", []), ["reviewer-spec", "reviewer-standards"])

    def test_working_again_tester_keeps_its_slot_under_pressure(self):
        self.complete()
        pane = self.table()["slots"]["tester"]
        next(a for a in self.fh.agents if a["pane_id"] == pane)["agent_status"] = "working"
        rr.update_state(self.box, 7, writer_cycle=2)
        runner = self.retry()
        self.drive.on("builder", (4, {"error": "停止在下一輪審查前"}))
        result = runner.verify(7)
        self.assertEqual(self.table()["slots"].get("tester"), pane)
        self.assertIn("tester#4 未建立", result.get("blocker", ""))

    def test_working_again_tester_leaves_room_for_only_one_new_writer(self):
        self.complete()
        pane = self.table()["slots"]["tester"]
        next(a for a in self.fh.agents if a["pane_id"] == pane)["agent_status"] = "working"
        rr.update_state(self.box, 7, writer_cycle=2)
        result = self.retry().verify(7)
        self.assertEqual(self.table()["slots"].get("tester"), pane)
        self.assertIn(pane, self.live())
        self.assertIn("tester#4", self.table()["slots"])
        self.assertIn("tester#5 未建立", result.get("blocker", ""))

    def test_saved_results_are_finished_without_another_run(self):
        result = self.retry(ignore=True, final=True).verify(7)
        self.assertNotIn("blocker", result, result)
        self.assertCountEqual(self.drive.finished_at_start["i7-claude-review-final"], REVIEW[:3])
        self.assertCountEqual(self.table().get("finished", []), REVIEW)

    def test_result_from_an_agent_older_than_the_round_is_not_finished(self):
        result = self.retry(ignore=True, drive=OldTesterDrive).verify(7)
        self.assertIn("沿用了舊的 agent", result.get("blocker", ""))
        self.assertIn("tester", self.table()["slots"])
        self.assertCountEqual(self.table().get("finished", []), ["reviewer-spec", "reviewer-standards"])

    def test_blocked_tester_survives_ignore_pr(self):
        self.complete()
        pane = self.table()["slots"]["tester"]
        next(a for a in self.fh.agents if a["pane_id"] == pane)["agent_status"] = "blocked"
        r = self.retry(ignore=True)
        result = r.verify(7)
        self.assertIn("tester#3 未建立", result.get("blocker", ""))
        self.assertEqual(self.table()["slots"]["tester"], pane)
        self.assertIn("reviewer-spec", self.table().get("finished", []))


if __name__ == "__main__":
    unittest.main()
