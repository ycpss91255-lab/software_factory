import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401
import lead  # noqa: E402
import lead_run  # noqa: E402
import round_restart as rr  # noqa: E402
from handoff import check_comment, parse  # noqa: E402
from test_lead_run import GOOD_BUILD, PASS_CHECKS, finding, make, ok  # noqa: E402
from test_round_restart_runner import Setup  # noqa: E402

HEAD_A, HEAD_B = "a" * 40, "b" * 40
SPEC_FAIL = finding("spec", checks=[dict(PASS_CHECKS["spec"][0], **{"pass": False, "reason": "舊程式碼壞了"})] + PASS_CHECKS["spec"][1:])
SPEC_FAIL2 = finding("spec", checks=[dict(PASS_CHECKS["spec"][0], **{"pass": False, "reason": "新程式碼還有問題"})] + PASS_CHECKS["spec"][1:])
RUNNING = (5, {"status": "running", "agent_status": "working"})


class CachingDrive:
    def __init__(self, inner):
        self.inner, self.cache, self.cached_hits = inner, {}, []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def __call__(self, argv):
        name = argv[argv.index("--name") + 1]
        with open(argv[argv.index("--task-file") + 1], encoding="utf-8") as f:
            task = f.read()
        with open(argv[argv.index("--schema-file") + 1], encoding="utf-8") as f:
            schema = json.load(f)
        key = (name, hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16])
        if key in self.cache:
            self.cached_hits.append(name)
            return self.cache[key]
        rc, out = self.inner(argv)
        if rc == 0:
            self.cache[key] = (rc, out)
        return rc, out


class Pilot:
    def __init__(self, pids=None):
        self.s = Setup()
        self.drive = CachingDrive(self.s.drive)
        self.head = HEAD_A
        self.pids = pids
        self.s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": self.head,
                                           "head_ref": "feat/7-demo"}
        self.runner = None

    def pid(self):
        return self.pids() if self.pids else "p-" + self.head[:4]

    def new_runner(self):
        s = self.s
        self.runner, _, _ = make(s.tmp, drive=self.drive, io=s.io, herdr_run=s.fh, clock=lambda: 100.0, patch_id_fn=self.pid)
        return self.runner

    def process(self, max_failures=6):
        r = self.new_runner()
        s = self.s

        class IO:
            log = []

            def verify(self, issue):
                return r.verify(issue)

            def fix(self, issue, feedback):
                self.log.append(("fix", feedback))
                r.fix(issue, feedback)

            def fix_rounds(self, issue):
                return r.fix_rounds(issue)

            def issue_url(self, issue):
                return "https://example.invalid/o/r/issues/7"

            def comment(self, issue, body):
                s.io.posted.append(body)
                return "https://example.invalid/c/1"

            def add_label(self, issue, label):
                self.log.append(("label", label))

            def notify(self, line):
                self.log.append(("notify", line))

        self.io = IO()
        try:
            return lead.run_issue(7, self.io, max_failures=max_failures)
        except lead_run.Waiting as w:
            return {"status": "waiting", "reason": w.reason}

    def fix_rounds(self):
        return rr.read_state(self.s.box, 7).get("fix_rounds", 0)

    def rounds(self):
        return rr.read_state(self.s.box, 7).get("rounds", {})

    def tasks(self, name):
        return self.s.drive.tasks.get(name, [])


def returned_once():
    p = Pilot()
    p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
    p.s.drive.on("review-spec", ok(SPEC_FAIL), ok(SPEC_FAIL2))
    first = p.process()
    assert first["status"] == "waiting", first
    assert p.fix_rounds() == 1
    return p


class NewCommitOpensANewRoundTest(unittest.TestCase):
    def test_after_the_builder_pushes_a_rerun_opens_round_two_and_counts_once(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        res = p.process()
        self.assertEqual(res["status"], "waiting")
        self.assertIn("2", p.rounds())
        self.assertEqual(p.rounds()["2"]["head"], HEAD_B)
        self.assertIn("i7-claude-review-spec-r2", p.s.drive.started)
        self.assertIn("i7-claude-tester-r2", p.s.drive.started)
        self.assertEqual(p.fix_rounds(), 2)
        self.assertNotIn("i7-claude-review-spec", p.drive.cached_hits)
        self.assertNotIn(("fix", p.rounds()["1"]["verdict"]["feedback"]), p.io.log)
        self.assertEqual(p.rounds()["1"]["head"], HEAD_A)

    def test_the_same_feedback_in_a_new_round_is_dispatched_to_the_builder_again(self):
        p = Pilot()
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.s.drive.on("review-spec", ok(SPEC_FAIL))
        self.assertEqual(p.process()["status"], "waiting")
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        builds = len(p.tasks("i7-codex-builder"))
        res = p.process()
        self.assertEqual(res["status"], "waiting")
        self.assertEqual(p.fix_rounds(), 2)
        self.assertEqual(len(p.tasks("i7-codex-builder")) - builds, 2)

    def test_the_builder_still_running_is_awaited_instead_of_rebuilt_or_rereviewed(self):
        p = returned_once()
        builds = len(p.tasks("i7-codex-builder"))
        for _ in range(3):
            self.assertEqual(p.process()["status"], "waiting")
        self.assertEqual(p.fix_rounds(), 1)
        self.assertEqual(list(p.rounds()), ["1"])
        later = p.tasks("i7-codex-builder")[builds:]
        self.assertTrue(later)
        self.assertTrue(all("本輪要處理的回饋" in t for t in later))

    def test_reruns_without_a_new_commit_neither_reuse_nor_count_and_terminate(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD))
        res = p.process()
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(p.fix_rounds(), 1)
        self.assertEqual(list(p.rounds()), ["1"])
        self.assertIn("head", p.s.io.posted[-1])
        res = p.process()
        self.assertEqual(p.fix_rounds(), 1)

    def test_legacy_round_without_a_head_is_stale(self):
        p = returned_once()
        st = rr.read_state(p.s.box, 7)
        for k in ("head", "fix"):
            st["rounds"]["1"].pop(k, None)
        rr.update_state(p.s.box, 7, rounds=st["rounds"])
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        p.process()
        self.assertIn("i7-claude-review-spec-r2", p.s.drive.started)
        self.assertEqual(p.fix_rounds(), 2)

    def test_a_different_patch_id_with_the_same_head_is_a_new_round(self):
        seq = ["p1", "p1", "p2"]
        p = Pilot(pids=lambda: seq.pop(0) if len(seq) > 1 else seq[0])
        p.s.drive.on("builder", ok(GOOD_BUILD))
        p.s.drive.on("review-spec", ok(SPEC_FAIL), ok(finding("spec")))
        r = p.new_runner()
        self.assertEqual(r.verify(7)["review"], "return")
        self.assertEqual(r.verify(7)["review"], "return")
        self.assertNotIn("i7-claude-review-spec-r2", p.s.drive.started)
        self.assertEqual(r.verify(7)["review"], "pass")
        self.assertIn("i7-claude-review-spec-r2", p.s.drive.started)


class ReviewTaskBindsHeadTest(unittest.TestCase):
    def test_the_review_task_names_the_head_and_patch_id_so_a_stale_result_file_never_matches(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        p.process()
        for name in ("i7-claude-review-spec", "i7-claude-review-spec-r2", "i7-claude-tester-r2"):
            self.assertTrue(p.tasks(name), name)
        self.assertIn(HEAD_A, p.tasks("i7-claude-review-spec")[0])
        self.assertIn(HEAD_B, p.tasks("i7-claude-review-spec-r2")[0])
        self.assertIn("p-bbbb", p.tasks("i7-claude-tester-r2")[0])

    def test_round_handoff_comments_carry_the_head_sha(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        p.process()
        rounds = [c for c in p.s.io.posted if "review-round:" in c]
        self.assertEqual([parse(c)["head_sha"] for c in rounds], [HEAD_A, HEAD_B])
        for c in rounds:
            self.assertEqual(check_comment(c), [])



class RunIssueCountsWhatTheRunnerCountsTest(unittest.TestCase):
    def make_io(self, results, counted):
        from test_lead import FakeIO as LeadFakeIO

        class IO(LeadFakeIO):
            n = 0

            def fix(self, issue, feedback):
                super().fix(issue, feedback)
                if counted:
                    IO.n += 1

            def fix_rounds(self, issue):
                return IO.n
        return IO(results)

    def test_a_return_the_runner_did_not_count_does_not_use_up_the_limit(self):
        bad = {"gates_ok": True, "review": "return", "feedback": "同一輪的結果"}
        io = self.make_io([bad, bad, bad, {"gates_ok": True, "review": "pass"}], counted=False)
        res = lead.run_issue(7, io, max_failures=2)
        self.assertEqual(res["status"], "done")
        self.assertIn("merge", io.log)

    def test_counted_returns_still_hit_the_limit(self):
        bad = {"gates_ok": True, "review": "return", "feedback": "新一輪的結果"}
        io = self.make_io([bad, bad, bad, {"gates_ok": True, "review": "pass"}], counted=True)
        res = lead.run_issue(7, io, max_failures=2)
        self.assertEqual(res["status"], "blocked")
        self.assertNotIn("merge", io.log)



class ResumeFromStateTest(unittest.TestCase):
    def runner(self, rounds, number=12, state="OPEN"):
        p = Pilot()
        p.s.io.pr_state = lambda issue: {"number": number, "state": state, "headRefOid": HEAD_A}
        rr.update_state(p.s.box, 7, fix_rounds=1, rounds=rounds)
        return p.new_runner()

    def test_a_reviewed_open_pr_resumes_at_verify(self):
        r = self.runner({"1": {"restarted": True, "pr": 12, "head": HEAD_A, "verdict": {"review": "return"}}})
        self.assertEqual(r.resume_state(7), {"stage": "verify"})
        self.assertTrue(r.ctx["built"])
        self.assertEqual(r.ctx["pr"], 12)

    def test_rounds_of_another_pr_do_not_count(self):
        r = self.runner({"1": {"restarted": True, "pr": 5, "verdict": {"review": "return"}}})
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertFalse(r.ctx["built"])


if __name__ == "__main__":
    unittest.main()
