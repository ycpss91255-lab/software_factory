import json
import os
import unittest

import _paths  # noqa: F401
import lead_run
import round_restart as rr  # noqa: E402
from test_lead_run import GOOD_BODY, GOOD_BUILD, make, ok  # noqa: E402
from test_lead_run_retire_writers import Base, SlotDrive, WRONG, val  # noqa: E402
from test_red_by_tester_chain import CHAIN, RecordsIO, chain_drive, names  # noqa: E402

PR = 533
FEEDBACK = ("分支沒有新的紅燈 commit：test-writer-r3 沒有 state 與結果檔，似乎沒有實際執行；"
            "herdr-tracks/tests/test_home_paths.py：matching_lines／constant_text 仍漏報相鄰字串字面值")
FIX = "由 test_writer 補上相鄰字串字面值的回歸案例，並讓掃描辨識解析器合併後的字串。"
FIRST = ("coordinator 決定（2026-12-08）\n\n決定：依 #566 重跑：重新建立第 2 輪寫測試 tester\n\n"
         "[decision:coordinator-e1ac6ecfb3]\n")
SECOND = ("coordinator 決定（2026-12-08）\n\n決定：依 #514 重開寫測試輪次，補相鄰字串字面值的紅燈樣本\n\n"
          "[decision:coordinator-7c1d00aa42]\n")


def agent(axis, rnd):
    suffix = "" if rnd == 1 else f"-r{rnd}"
    return {"id": f"{axis}-r{rnd}", "name": f"i7-claude-review-{axis}{suffix}"}


def pilot_b_state(hold=None):
    rounds = {}
    for k in (1, 2, 3):
        rounds[str(k)] = {"started": 100.0 + k, "restarted": True, "pr": PR, "head": "29c61bc6cc37cf5a7145d5693e13e3f0d604e054",
                          "patch_id": "e1a2ec72d11e0a22b0a00bbafd132c3b92a9c08e",
                          "agents": {a: agent(a, k) for a in ("spec", "standards", "tester")}, "retired": []}
    rounds["3"].update(stages={"code_review": "return"},
                       verdict={"review": "return", "feedback": FIX, "suggestions": [], "pre_existing": []},
                       fix={"feedback": FIX, "done": False})
    st = {"branch": "feat/7-demo", "writers_done": 1, "rounds": rounds, "fix_rounds": 1, "writer_cycle": 2,
          "writer_feedback": FEEDBACK}
    if hold:
        st["tests_wrong_hold"] = hold
    return st


class PrIO(RecordsIO):
    def __init__(self):
        super().__init__()
        self.branch = None

    def pr_state(self, issue):
        return {"number": PR, "state": "OPEN", "headRefOid": "29c61bc6cc37", "headRefName": self.branch}

    def issue_comments(self, issue):
        return [r["body"] for r in self.records]


class PilotBRerunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.box = os.path.join(self.tmp, "box")
        self.io = PrIO()

    def rerun(self, builder=None):
        d = chain_drive(builder=builder)
        r, d, _ = make(self.tmp, drive=d, resolved=CHAIN, io=self.io)
        r.bind(self.io)
        self.assertEqual(r.resume_state(7), {"stage": "verify"})
        res = r.verify(7)
        return r, d, res

    def seed(self, hold_on_first=False):
        self.io.records.append({"author": "lead-acct", "body": FIRST})
        hold = None
        if hold_on_first:
            r, _, _ = make(self.tmp, resolved=CHAIN, io=self.io)
            hold = {"cycle": 2, "decision": rr.decision_key(r.owner_decisions())}
        os.makedirs(self.box, exist_ok=True)
        rr.update_state(self.box, 7, **pilot_b_state(hold))

    def test_pilot_b_rerun_runs_the_unfinished_writer_cycle_before_the_fix_builder(self):
        self.seed()
        _, d, _ = self.rerun()
        order = names(d)
        self.assertIn("i7-codex-test-writer-r3", order)
        self.assertLess(order.index("i7-claude-test-writer-r4"), order.index("i7-codex-builder"))
        self.assertIn("matching_lines", d.tasks["i7-codex-test-writer-r3"][0])

    def test_pilot_b_rerun_records_the_cycle_as_done(self):
        self.seed()
        self.rerun()
        self.assertEqual(rr.read_state(self.box, 7).get("writers_done"), 2)


    def writers(self, d):
        return [n for n in names(d) if "test-writer" in n]

    def test_pilot_b_new_decision_reopens_the_writers_before_the_fix_builder(self):
        self.seed(hold_on_first=True)
        self.io.records.append({"author": "lead-acct", "body": SECOND})
        _, d, _ = self.rerun()
        self.assertEqual(self.writers(d), ["i7-codex-test-writer-r5", "i7-claude-test-writer-r6"])
        self.assertLess(names(d).index("i7-claude-test-writer-r6"), names(d).index("i7-codex-builder"))
        task = d.tasks["i7-codex-test-writer-r5"][0]
        self.assertIn("補相鄰字串字面值的紅燈樣本", task)
        self.assertIn("matching_lines", task)

    def test_pilot_b_reopen_resets_the_strike_count(self):
        self.seed(hold_on_first=True)
        self.io.records.append({"author": "lead-acct", "body": SECOND})
        r, d, _ = self.rerun()
        st = rr.read_state(self.box, 7)
        self.assertEqual((st.get("writer_cycle"), st.get("writer_base"), st.get("writers_done")), (3, 3, 3))
        self.assertIsNone(st.get("tests_wrong_hold"))
        self.assertIn("第三次一律上報", d.tasks["i7-codex-builder"][0])


    def test_reopen_without_a_pending_fix_still_sends_the_builder_after_the_writers(self):
        self.seed(hold_on_first=True)
        st = rr.read_state(self.box, 7)
        st["rounds"]["3"]["fix"]["done"] = True
        rr.update_state(self.box, 7, rounds=st["rounds"])
        self.io.records.append({"author": "lead-acct", "body": SECOND})
        _, d, _ = self.rerun()
        order = names(d)
        self.assertIn("i7-codex-builder", order)
        self.assertLess(order.index("i7-claude-test-writer-r6"), order.index("i7-codex-builder"))

    def wrong(self, decision="none"):
        return ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision=decision, blockers=["仍漏報 Path 斜線運算"]))

    def test_pilot_b_tests_wrong_after_the_reopen_goes_back_to_the_writers_once(self):
        self.seed(hold_on_first=True)
        self.io.records.append({"author": "lead-acct", "body": SECOND})
        _, d, res = self.rerun([self.wrong(), ok(GOOD_BUILD)])
        self.assertNotIn("回報測試有誤", res.get("blocker") or "", res)
        self.assertEqual(names(d).count("i7-codex-builder"), 2)
        self.assertEqual(self.writers(d), ["i7-codex-test-writer-r5", "i7-claude-test-writer-r6",
                                           "i7-codex-test-writer-r7", "i7-claude-test-writer-r8"])

    def test_bypass_finished_writer_cycle_on_rerun_goes_to_the_fix_builder_only(self):
        self.seed()
        rr.update_state(self.box, 7, writers_done=2)
        _, d, _ = self.rerun()
        self.assertEqual(self.writers(d), [])
        self.assertIn("i7-codex-builder", names(d))

    def test_bypass_rerun_without_a_new_decision_does_not_reopen_and_escalates(self):
        self.seed(hold_on_first=True)
        rr.update_state(self.box, 7, writers_done=2)
        _, d, res = self.rerun([self.wrong("permission")])
        self.assertEqual(self.writers(d), [])
        self.assertEqual(res.get("reason"), "coordinator_decision", res)
        self.assertEqual(rr.read_state(self.box, 7).get("writer_cycle"), 2)


class PilotBLayoutTest(Base):
    def test_reopened_fix_waits_for_second_writer_across_retries_and_restart(self):
        self.seed(("builder", "reviewer-spec", "reviewer-standards", "tester"))
        rr.update_state(self.box, 7, **pilot_b_state(), writer_base=2)
        io = PrIO()
        drive = SlotDrive(self.fh, self.box, [WRONG, ok(GOOD_BUILD)])
        waiting = True
        builder_states = []

        def dispatch(argv):
            name = val(argv, "--name")
            if name == "i7-codex-builder":
                state = rr.read_state(self.box, 7)
                builder_states.append((state["writer_cycle"], state["writers_done"], set(self.table()["slots"])))
            result = drive(argv)
            if waiting and name == "i7-claude-test-writer-r6" and result[0] == 0:
                return 5, json.dumps(dict(status="running", agent_status="working"))
            return result

        def resume():
            runner, _, _ = make(self.tmp, drive=dispatch, resolved=CHAIN, io=io, herdr_run=self.fh)
            runner.bind(io)
            self.assertEqual(runner.resume_state(7), {"stage": "verify"})
            return runner

        runner = resume()
        for attempt in range(5):
            if attempt == 3:
                runner = resume()
            with self.assertRaises(lead_run.DriverRunning, msg=builder_states):
                runner.verify(7)
            self.assertEqual(len(builder_states), 1, builder_states)
            self.assertEqual(names(drive)[-1], "i7-claude-test-writer-r6")
            state = rr.read_state(self.box, 7)
            self.assertEqual((state["writer_cycle"], state["writers_done"]), (3, 2))
        waiting = False
        runner.verify(7)
        self.assertEqual(len(builder_states), 2)
        cycle, done, slots = builder_states[-1]
        self.assertEqual((cycle, done), (3, 3))
        self.assertFalse({"tester#6", "tester#7"} & slots)
        self.assertTrue(any("-tester" in name for name in drive.finished_at_start))

    def test_pilot_b_184x54_fix_round_writers_get_slots_after_round_three(self):
        self.seed(("builder", "reviewer-spec", "reviewer-standards", "tester"))
        state = pilot_b_state()
        state["rounds"]["3"]["pr"] = 12
        rr.update_state(self.box, 7, **state)
        r = self.runner()
        r.ctx.update(pr=12, built=True, round=1)
        res = r.verify(7)
        self.assertNotIn("寫測試的 tester", res.get("blocker") or "", res)
        self.assertNotIn("未建立", self.log())
        self.assertIn("收掉已完成的 tester#4", self.log())
        self.assertIn("收掉已完成的 tester#5", self.log())
        self.assertIn("builder", self.drive.slots_at["i7-codex-builder"])


class ReopenedWriterRetryTest(Base):
    def start(self, waiting, replies):
        self.waiting = waiting
        self.drive = SlotDrive(self.fh, self.box, replies)
        self.dispatched = []

    def dispatch(self, argv):
        name = val(argv, "--name")
        if name == "i7-codex-builder":
            state = rr.read_state(self.box, 7)
            self.dispatched.append((state.get("writer_cycle", 1), state["writers_done"], set(self.table()["slots"])))
        result = self.drive(argv)
        if name == self.waiting and result[0] == 0:
            return 5, json.dumps(dict(status="running", agent_status="working"))
        return result

    def assert_waits(self, make_runner, cycle):
        runner = make_runner()
        writer = self.waiting
        for attempt in range(5):
            if attempt == 3:
                runner = make_runner()
            with self.assertRaises(lead_run.DriverRunning, msg=self.dispatched):
                runner.verify(7)
            self.assertEqual(len(self.dispatched), 1, self.dispatched)
            self.assertEqual(names(self.drive)[-1], writer)
            state = rr.read_state(self.box, 7)
            self.assertEqual((state["writer_cycle"], state["writers_done"]), (cycle, cycle - 1))
        self.waiting = None
        return runner

    def assert_dispatched_once_after_writers(self, cycle, slots):
        self.assertEqual(len(self.dispatched), 2, self.dispatched)
        self.assertEqual(self.dispatched[-1][:2], (cycle, cycle))
        self.assertFalse(slots & self.dispatched[-1][2])

    def check_approved_fix(self, restart):
        self.seed(("builder",))
        state = pilot_b_state()
        state.update(writers_done=None, writer_feedback=None, writer_base=2)
        rr.update_state(self.box, 7, **state)
        self.start("i7-claude-test-writer-r6", [WRONG, ok(GOOD_BUILD)])
        io = PrIO()

        def resume():
            runner, _, _ = make(self.tmp, drive=self.dispatch, resolved=CHAIN, io=io, herdr_run=self.fh)
            runner.bind(io)
            self.assertEqual(runner.resume_state(7), {"stage": "verify"})
            return runner

        runner = resume()
        for attempt in range(3):
            if restart and attempt:
                runner = resume()
            with self.assertRaises(lead_run.DriverRunning, msg=self.dispatched):
                runner.verify(7)
            self.assertEqual([entry[:2] for entry in self.dispatched], [(2, None)])
            self.assertEqual(names(self.drive)[-1], self.waiting)
            self.assertEqual(rr.read_state(self.box, 7)["writer_cycle"], 3)
        self.waiting = None
        runner.verify(7)
        self.assert_dispatched_once_after_writers(3, {"tester#6", "tester#7"})

    def test_approved_fix_waits_for_second_writer_on_retry(self):
        self.check_approved_fix(False)

    def test_approved_fix_waits_for_second_writer_on_restart(self):
        self.check_approved_fix(True)

    def test_approved_gate_fix_waits_for_second_writer_across_retry_and_restart(self):
        self.seed(("builder",))
        state = pilot_b_state()
        state.update(writers_done=None, writer_feedback=None, writer_base=2, fix_rounds=3)
        state["rounds"]["3"]["fix"]["done"] = True
        rr.update_state(self.box, 7, **state)
        self.start("i7-claude-test-writer-r6", [WRONG, ok(GOOD_BUILD)])
        io = PrIO()
        complete = io.snap
        io.snap = dict(complete, body=GOOD_BODY.replace("Closes #7", ""))

        def resume():
            runner, _, _ = make(self.tmp, drive=self.dispatch, resolved=CHAIN, io=io, herdr_run=self.fh)
            runner.bind(io)
            self.assertEqual(runner.resume_state(7), {"stage": "verify"})
            return runner

        runner = resume()
        for attempt in range(3):
            if attempt == 2:
                runner = resume()
            with self.assertRaises(lead_run.DriverRunning, msg=self.dispatched):
                runner.fix(7, runner.verify(7)["feedback"])
            self.assertEqual([entry[:2] for entry in self.dispatched], [(2, None)])
            self.assertEqual(names(self.drive)[-1], self.waiting)
            self.assertEqual(rr.read_state(self.box, 7)["writer_cycle"], 3)
        self.waiting = None
        io.snap = complete
        result = runner.verify(7)
        self.assertNotIn("blocker", result, result)
        self.assert_dispatched_once_after_writers(3, {"tester#6", "tester#7"})
        self.assertTrue(any("-tester" in name for name in self.drive.finished_at_start))

    def test_first_build_waits_for_second_writer_across_retries_and_restart(self):
        self.start("i7-claude-test-writer-r4", [WRONG, ok(GOOD_BUILD)])

        def runner():
            return make(self.tmp, drive=self.dispatch, resolved=CHAIN, herdr_run=self.fh)[0]

        result = self.assert_waits(runner, 2).verify(7)
        self.assertNotIn("blocker", result, result)
        self.assert_dispatched_once_after_writers(2, {"tester#4", "tester#5"})
        self.assertIn("i7-claude-tester", self.drive.finished_at_start)

    def test_base_sync_waits_for_second_writer_across_retries_and_restart(self):
        self.seed(("builder",))
        sync = dict(pr=PR, head="29c61bc6cc37", feedback="合併目標分支", task="合併目標分支", writer_cycle=2, decision=None)
        rr.update_state(self.box, 7, branch="feat/7-demo", writer_cycle=2, writer_base=2, writers_done=2,
                        rounds={"1": {"pr": PR}}, pending_sync=sync)
        running = (5, dict(status="running", agent_status="working"))
        self.start("i7-claude-test-writer-r6", [WRONG, running])
        io = PrIO()

        def runner():
            r, _, _ = make(self.tmp, drive=self.dispatch, resolved=CHAIN, io=io, herdr_run=self.fh)
            r.bind(io)
            self.assertEqual(r.resume_state(7), {"stage": "verify"})
            return r

        resumed = self.assert_waits(runner, 3)
        with self.assertRaises(lead_run.DriverRunning):
            resumed.verify(7)
        self.assert_dispatched_once_after_writers(3, {"tester#6", "tester#7"})


if __name__ == "__main__":
    unittest.main()
