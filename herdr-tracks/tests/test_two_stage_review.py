import contextlib
import io
import json
import os
import unittest

import _paths  # noqa: F401
import lead  # noqa: E402
import lead_run  # noqa: E402
import role_chain  # noqa: E402
import roles  # noqa: E402
import round_restart as rr  # noqa: E402
from init_helpers import complete_marker  # noqa: E402
from test_lead_run import PASS_CHECKS, finding, make, ok  # noqa: E402
import test_gate_fail_count as g  # noqa: E402
from test_lead import FakeIO as LeadIO  # noqa: E402
from test_lead_run import FakeDrive, FakeIO  # noqa: E402
from test_round_restart_runner import Setup  # noqa: E402
from test_stale_verdict import RUNNING, CachingDrive  # noqa: E402
from test_tester_approvals import blocked  # noqa: E402
from test_red_by_tester_chain import CHAIN  # noqa: E402

TWO = json.loads(json.dumps(CHAIN))
TWO["accounts"].update(final_reviewer="fin-acct")
CODEX_REVIEW = {"coding": "codex", "review": "codex", "final_review": "claude"}


def dry_run(roles_toml, accounts='final_reviewer = "fin-acct"\n'):
    tmp = _paths.tmpdir()
    ws = os.path.join(tmp, "p_ws")
    p = os.path.join(tmp, "c.toml")
    with open(p, "w", encoding="utf-8") as f:
        f.write("[roles]\n" + roles_toml + '[forge]\nrepo = "o/r"\n[forge.accounts]\nadmin = "adm"\nlead = "led"\n'
                'builder = "bld"\ntest_writer = "tw"\nacceptance = "acc"\nreviewer = "rev"\n' + accounts)
    complete_marker(ws)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", ws, "--cwd", tmp, "--base", "main",
                            "--dry-run"])
    return rc, out.getvalue()


class RetiredCodingReviewRuleTest(unittest.TestCase):
    def test_same_vendor_code_review_is_no_violation_when_final_review_differs(self):
        self.assertEqual(roles.violation_ids({"roles": CODEX_REVIEW}), [])
        self.assertEqual(role_chain.violation_ids(CODEX_REVIEW, None), [])

    def test_lead_run_accepts_codex_code_review_of_a_codex_builder(self):
        rc, out = dry_run('coding = "codex"\nreview = "codex"\nfinal_review = "claude"\n')
        self.assertEqual(rc, 0, out)
        self.assertNotIn("#308", out)

    def test_final_review_with_the_builder_vendor_is_still_refused(self):
        rc, out = dry_run('coding = "codex"\nreview = "claude"\nfinal_review = "codex"\n')
        self.assertEqual(rc, 1, out)
        self.assertIn("final_review", out)


class StepsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def steps(self, resolved, rnd=1):
        r, _, _ = make(self.tmp, resolved=resolved)
        return {s["axis"]: s for s in r.steps(rnd) if s["axis"]}

    def test_two_stage_lists_code_review_then_the_final_reviewer(self):
        st = self.steps(TWO)
        self.assertEqual({k: (st[k]["kind"], st[k]["gh_user"]) for k in ("spec", "standards")},
                         {"spec": ("codex", "rev"), "standards": ("codex", "rev")})
        fin = st["final"]
        self.assertEqual((fin["name"], fin["kind"], fin["gh_user"], fin["role"]),
                         ("i7-claude-review-final", "claude", "fin-acct", "final_review"))

    def test_acceptance_tester_keeps_its_own_agent_without_the_test_writer_chain(self):
        res = json.loads(json.dumps(TWO))
        del res["accounts"]["test_writer"]
        st = self.steps(res)
        self.assertEqual(st["tester"]["kind"], "claude")
        self.assertEqual(st["spec"]["kind"], "codex")

    def test_final_reviewer_is_a_new_agent_every_round(self):
        self.assertEqual(self.steps(TWO, 2)["final"]["name"], "i7-claude-review-final-r2")

    def test_without_final_reviewer_account_there_is_one_review_stage(self):
        st = self.steps(CHAIN)
        self.assertNotIn("final", st)
        self.assertEqual(st["spec"]["kind"], "claude")

    def test_dry_run_plan_says_two_stage_and_lists_the_final_reviewer(self):
        rc, out = dry_run('coding = "codex"\nreview = "claude"\n', 'final_reviewer = "fin-acct"\n')
        self.assertEqual(rc, 0, out)
        plan = json.loads(out.splitlines()[0])
        self.assertTrue(plan["two_stage_review"])
        self.assertIn(("i7-claude-review-final", "claude", "fin-acct"),
                      [(s["name"], s["kind"], s["gh_user"]) for s in plan["steps"]])
        rc, out = dry_run('coding = "codex"\nreview = "claude"\n', accounts="")
        self.assertEqual(rc, 1, out)
        self.assertIn("[forge.accounts] final_reviewer", json.loads(out.splitlines()[0])["error"])


FINAL_PASS = {"verdict": "pass", "summary": "整個 PR 可合併", "fixes": []}
FINAL_FIXES = {"verdict": "fixes", "summary": "缺錯誤輸入的處理", "fixes": ["parse() 遇到空字串會丟 IndexError，要回報錯誤"]}
SPEC_FAIL = [dict(c, **({"pass": False, "reason": "缺驗收項"} if c["id"] == "requirements_met" else {}))
             for c in PASS_CHECKS["spec"]]


def two_stage(final=(FINAL_PASS,), spec=None, resolved=TWO):
    s = Setup(resolved=resolved)
    s.drive.on("test-writer", ok({"status": "done", "summary": "紅燈", "blockers": [], "red_commits": ["a1b2c3d"],
                                  "approvals": []}))
    if spec is not None:
        s.drive.on("review-spec", ok(finding("spec", checks=spec)))
    s.drive.on("review-final", *[f if isinstance(f, tuple) else ok(f) for f in final])
    return s


def called(s):
    return [c[c.index("--name") + 1] for c in s.drive.calls]


class FinalStageTest(unittest.TestCase):
    def test_final_review_runs_only_after_the_code_review_passes(self):
        s = two_stage()
        res = s.r.verify(7)
        self.assertEqual(res["review"], "pass")
        n = called(s)
        self.assertEqual(n[-1], "i7-claude-review-final")
        for first in ("i7-codex-review-spec", "i7-codex-review-standards", "i7-claude-tester"):
            self.assertLess(n.index(first), n.index("i7-claude-review-final"))

    def test_final_task_carries_the_code_review_and_acceptance_results(self):
        s = two_stage()
        s.r.verify(7)
        task = s.drive.tasks["i7-claude-review-final"][0]
        self.assertIn("最後把關", task)
        self.assertIn("帳號 fin-acct", task)
        self.assertIn("requirements_met", task)
        self.assertIn('"axis": "tester"', task)
        self.assertIn("final-r1", task)

    def test_failed_code_review_never_reaches_the_final_reviewer(self):
        s = two_stage(spec=SPEC_FAIL)
        res = s.r.verify(7)
        self.assertEqual(res["review"], "return")
        self.assertIn("缺驗收項", res["feedback"])
        self.assertNotIn("i7-claude-review-final", called(s))

    def test_final_fixes_go_back_to_the_builder_and_restart_from_the_code_review(self):
        s = two_stage(final=(FINAL_FIXES, FINAL_PASS))
        res = s.r.verify(7)
        self.assertEqual(res["review"], "return")
        self.assertIn("parse() 遇到空字串會丟 IndexError", res["feedback"])
        s.r.fix(7, res["feedback"])
        self.assertIn("parse() 遇到空字串會丟 IndexError", s.drive.tasks["i7-codex-builder"][-1])
        res = s.r.verify(7)
        self.assertEqual(res["review"], "pass")
        n = called(s)
        self.assertLess(n.index("i7-codex-review-spec-r2"), n.index("i7-claude-review-final-r2"))
        self.assertIn("i7-codex-review-standards-r2", n)


def same_vendor_final(override=None):
    res = json.loads(json.dumps(TWO))
    res["chain"]["final_review"] = "codex"
    res["same_vendor_override"] = override
    return res


class FinalBypassTest(unittest.TestCase):
    def test_final_reviewer_with_the_builder_vendor_and_no_init_record_is_refused(self):
        s = two_stage(resolved=same_vendor_final())
        res = s.r.verify(7)
        self.assertEqual(res.get("reason"), "coordinator_decision", res)
        self.assertIn("final_review", res["blocker"])
        self.assertFalse(any("review" in n for n in called(s)), called(s))

    def test_init_recorded_same_vendor_override_lets_the_final_reviewer_run(self):
        s = two_stage(resolved=same_vendor_final("token 不足，使用者在 init 確認"))
        res = s.r.verify(7)
        self.assertEqual(res["review"], "pass")
        call = next(c for c in s.drive.calls if c[c.index("--name") + 1] == "i7-codex-review-final")
        self.assertEqual(call[call.index("--kind") + 1], "codex")

    def test_final_review_by_a_first_stage_agent_is_refused(self):
        s = two_stage()

        def reuse_spec_session(name):
            if name.startswith("i7-claude-review-final"):
                spec = s.drive.launched["i7-codex-review-spec"]
                s.fh.agents[-1]["agent_session"] = dict(spec["agent_session"])
        s.drive.after_start = reuse_spec_session
        res = s.r.verify(7)
        self.assertEqual(res.get("reason"), "coordinator_decision", res)
        self.assertIn("final-r1", res["blocker"])
        self.assertNotEqual(res.get("review"), "pass")

    def test_final_review_by_a_test_writer_is_refused(self):
        for writer in ("i7-codex-test-writer", "i7-claude-test-writer-r2"):
            with self.subTest(writer=writer):
                s = two_stage()

                def reuse_writer_session(name):
                    if name.startswith("i7-claude-review-final"):
                        s.fh.agents[-1]["agent_session"] = dict(s.drive.launched[writer]["agent_session"])
                s.drive.after_start = reuse_writer_session
                res = s.r.verify(7)
                self.assertEqual(called(s)[-1], "i7-claude-review-final")
                self.assertEqual(res.get("reason"), "coordinator_decision", res)
                self.assertIn("final-r1", res["blocker"])
                self.assertNotEqual(res.get("review"), "pass")


HEAD = "c" * 40
PASS = {"review": "pass", "feedback": "", "suggestions": [], "pre_existing": []}


def rec(**kw):
    out = {"pr": 12, "head": HEAD, "patch_id": "p1", "verdict": PASS}
    out.update(kw)
    return out


class MergeGateTest(unittest.TestCase):
    def runner(self, rounds, resolved=TWO):
        r, _, _ = make(_paths.tmpdir(), resolved=resolved)
        rr.update_state(r.box, 7, rounds=rounds)
        return r

    def guard(self, rounds, head=HEAD, resolved=TWO):
        return self.runner(rounds, resolved).merge_guard(7, {"repo": "o/r", "pr": 12, "base": "agent", "head_sha": head})

    def test_pass_without_any_stage_record_is_refused(self):
        self.assertIn("最後把關", self.guard({"1": rec()}))

    def test_only_the_code_review_pass_is_refused(self):
        self.assertIn("最後把關", self.guard({"1": rec(stages={"code_review": "pass"})}))

    def test_final_fixes_is_refused(self):
        self.assertIn("最後把關", self.guard({"1": rec(stages={"code_review": "pass", "final": "fixes"})}))

    def test_both_stages_passed_on_this_head_is_allowed(self):
        self.assertIsNone(self.guard({"1": rec(stages={"code_review": "pass", "final": "pass"})}))

    def test_both_stages_on_another_head_is_refused(self):
        self.assertIsNotNone(self.guard({"1": rec(stages={"code_review": "pass", "final": "pass"})}, head="d" * 40))

    def test_reused_round_follows_its_source(self):
        both = {"code_review": "pass", "final": "pass"}
        self.assertIsNone(self.guard({"1": rec(stages=both), "2": rec(reused_from=1)}))
        self.assertIsNotNone(self.guard({"1": rec(stages={"code_review": "pass"}), "2": rec(reused_from=1)}))

    def test_single_stage_setup_is_not_gated(self):
        self.assertIsNone(self.guard({"1": rec()}, resolved=CHAIN))

    def test_run_issue_skipping_the_final_review_never_merges(self):
        r = self.runner({"1": rec(stages={"code_review": "pass"})})
        io = LeadIO([{"gates_ok": True, "review": "pass"}])
        io.merge_guard = r.merge_guard
        res = lead.run_issue(7, io)
        self.assertNotIn("merge", io.log)
        self.assertNotEqual(res["status"], "done")

    def test_verified_two_stage_pass_opens_the_gate(self):
        s = two_stage()
        self.assertEqual(s.r.verify(7)["review"], "pass")
        self.assertIsNone(s.r.merge_guard(7, None))

    def test_bound_runner_exposes_the_gate_to_lead(self):
        s = two_stage()
        io = s.r.bind(LeadIO([]))
        self.assertEqual(io.merge_guard, s.r.merge_guard)


class ResumeTest(unittest.TestCase):
    def test_rerun_while_the_final_reviewer_runs_keeps_the_round_and_gate_closed(self):
        s = two_stage(final=(RUNNING, FINAL_PASS))
        drive = CachingDrive(s.drive)
        s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": HEAD, "head_ref": "feat/7-demo"}
        handoff = {k: v for k, v in g.TESTER.items() if k != "id"}
        handoff.update(phase="review", role="reviewer", head_sha=HEAD, task_hash="final-r1")
        s.io.snap = dict(s.io.snap, comments=[g.cmt(handoff, author="fin-acct", prose="## final-r1 最後把關")])

        def runner():
            r, _, _ = make(s.tmp, drive=drive, io=s.io, herdr_run=s.fh, clock=lambda: 100.0, patch_id_fn=lambda: "p1",
                           resolved=TWO)
            return r
        first = runner()
        with self.assertRaises(lead_run.Waiting):
            first.verify(7)
        self.assertIsNotNone(first.merge_guard(7, None))
        second = runner()
        second.ctx.update(pr=12, built=True)
        self.assertEqual(second.verify(7)["review"], "pass")
        self.assertNotIn("i7-codex-review-spec-r2", called(s))
        self.assertNotIn("i7-claude-review-final-r2", called(s))
        self.assertEqual(called(s).count("i7-codex-review-spec"), 1)
        self.assertIsNone(second.merge_guard(7, None))


class FinalApprovalTest(unittest.TestCase):
    def test_final_reviewer_stopped_at_an_approval_prompt_gets_its_own_approve_cmd(self):
        rc, out = blocked("/box/i7-claude-review-final.0123456789abcdef.result.json")
        s = two_stage(final=((rc, json.loads(out)),))
        with self.assertRaises(lead_run.Waiting) as cm:
            s.r.verify(7)
        w = cm.exception
        fin = next(st for st in s.r.steps() if st["axis"] == rr.FINAL)
        hits = [c for c in w.approve_cmds if f"--agent {fin['name']} " in c]
        self.assertEqual(len(hits), 1, w.approve_cmds)
        self.assertIn("--role reviewer", hits[0])
        self.assertIn("--kind claude", hits[0])


class FinalHandoffRedoTest(unittest.TestCase):
    def test_bad_final_handoff_goes_back_to_that_rounds_final_reviewer(self):
        bad = dict(g.TESTER, phase="review", role="reviewer")
        d = FakeDrive()
        d.on("review-final", ok(FINAL_PASS))
        d.on("builder", ok({}))
        tmp = _paths.tmpdir()
        resolved = json.loads(json.dumps(TWO))
        del resolved["accounts"]["test_writer"]
        r, d, _ = make(tmp, drive=d, resolved=resolved, box=os.path.join(tmp, "box"),
                       io=FakeIO(snap=g.snap(g.cmt(bad, author="fin-acct", prose="## final-r2 最後把關"))))
        r.ctx.update(pr=12, built=True)
        res = r.verify(7)
        self.assertNotIn("blocker", res)
        r.fix(7, res["feedback"])
        self.assertEqual(called(type("S", (), {"drive": d})), ["i7-claude-review-final-r2"])
        call = d.calls[-1]
        self.assertEqual(call[call.index("--gh-user") + 1], "fin-acct")
        self.assertIn("verdict", d.tasks["i7-claude-review-final-r2"][-1])


class ReviewSettingsTest(unittest.TestCase):
    def test_review_model_is_not_passed_to_a_code_review_agent_of_another_cli(self):
        res = json.loads(json.dumps(TWO))
        res["agent_settings"] = dict(res["agent_settings"], review={"kind": "claude", "model": "claude-x", "effort": "high"},
                                     tester={"kind": "claude", "model": "claude-x", "effort": None})
        s = two_stage(resolved=res)
        s.r.verify(7)
        by = {c[c.index("--name") + 1]: c for c in s.drive.calls}
        self.assertNotIn("--model", by["i7-codex-review-spec"])
        self.assertNotIn("--effort", by["i7-codex-review-standards"])
        self.assertIn("claude-x", by["i7-claude-tester"])


if __name__ == "__main__":
    unittest.main()
