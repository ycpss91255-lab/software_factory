import io as _io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import coordinator  # noqa: E402
import decisions  # noqa: E402
import handoff  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
from init_helpers import complete_marker  # noqa: E402
from test_decisions import block, comment_for, dec  # noqa: E402
from test_lead import CMT, FakeIO as LeadFakeIO  # noqa: E402
from test_lead_io import FakeRun  # noqa: E402
from test_lead_resume import OPEN, ResumeIOForRunner, _block, _comment  # noqa: E402
from test_lead_run import make  # noqa: E402

CLOSED_STAGE = {"stage": "closed", "pr": 12, "head_sha": "abc1234", "reported": False}
MERGED_STAGE = {"stage": "wrapup", "pr": 12, "head_sha": "abc1234", "reported": False}


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class TeamIO(LeadFakeIO):
    def __init__(self, results=(), resume=None, fail=(), merge_exc=None):
        super().__init__(results)
        self.resume, self.fail, self.merge_exc, self.modes = resume, set(fail), merge_exc, []

    def resume_state(self, issue):
        return self.resume

    def begin_close(self, outcome, pr):
        self.modes.append((outcome, pr))

    def close_agents(self, issue):
        self.log.append("close_agents")
        if "close_agents" in self.fail:
            raise lead_io.GhError("關閉後仍有殘留：i7-codex-builder")

    def cleanup(self, issue):
        self.log.append("cleanup")
        if "cleanup" in self.fail:
            raise lead_io.GhError("worktree 有未提交內容")

    def merge(self, issue):
        self.log.append("merge")
        if self.merge_exc:
            raise self.merge_exc
        return {"pr": 12, "head_sha": "abc1234"}

    def labels_added(self):
        return [x for x in self.log if isinstance(x, tuple) and x[0] == "label"]


class HookCase(unittest.TestCase):
    def setUp(self):
        self._saved = list(lead.CLEANUP_HOOKS)
        self.addCleanup(lambda: lead.CLEANUP_HOOKS.__setitem__(slice(None), self._saved))
        lead.CLEANUP_HOOKS.clear()


class DecisionAuditIO(TeamIO):
    def __init__(self, *bodies):
        super().__init__()
        self.bodies = bodies

    def issue_comments(self, issue, fresh=False):
        return list(self.bodies) if issue == 7 else []

    def issue_comment_records(self, issue, fresh=False):
        return [{"author": "lead", "body": body} for body in self.issue_comments(issue, fresh)]


class CloseDecisionAuditTest(HookCase):
    def assert_stopped(self, io, reason, **options):
        result = lead.close_team(7, io, "merged", 12, "abc1234", **options)
        self.assertNotEqual(result["status"], "done")
        self.assertNotIn("close_agents", io.log)
        self.assertNotIn("cleanup", io.log)
        self.assertRegex(json.dumps([result, io.comments], ensure_ascii=False), reason)

    def test_missing_decision_stops_before_cleanup_even_on_retry(self):
        for reported in (False, True):
            with self.subTest(reported=reported):
                io = DecisionAuditIO(handoff.render("交接", block(dec(id="missing-74"))), comment_for(dec()))
                self.assert_stopped(io, "missing-74", reported=reported)

    def test_bypass_matching_marker_does_not_authorize_builder(self):
        io = DecisionAuditIO(handoff.render("交接", block(dec(by="builder"))), comment_for(dec()))
        self.assert_stopped(io, "無權|未授權|unauthorized", reported=False)

    def test_blocked_without_explanation_stops_close(self):
        io = DecisionAuditIO(handoff.render("交接", block(status="blocked")))
        self.assert_stopped(io, "必須列出 blockers 或 decisions", reported=False)

    def test_bypass_unmerged_close_is_audited_too(self):
        for outcome in ("closed", "abandoned"):
            with self.subTest(outcome=outcome):
                io = DecisionAuditIO(handoff.render("交接", block(dec(id="missing-74"))))
                result = lead.close_team(7, io, outcome, 12, "abc1234", False, reason="需求取消")
                self.assertNotEqual(result["status"], "done")
                self.assertNotIn("close_agents", io.log)
                self.assertNotIn("cleanup", io.log)
                self.assertRegex(json.dumps([result, io.comments], ensure_ascii=False), "missing-74")

    def test_bypass_unreadable_comments_do_not_count_as_audited(self):
        class Unreadable(DecisionAuditIO):
            def issue_comments(self, issue, fresh=False):
                raise lead_io.GhError("留言讀取被拒")

        io = Unreadable()
        try:
            status = lead.close_team(7, io, "merged", 12, "abc1234", False)["status"]
        except lead_io.GhError:
            status = "raised"
        self.assertNotEqual(status, "done")
        self.assertNotIn("close_agents", io.log)
        self.assertNotIn("cleanup", io.log)

    def test_legacy_strings_do_not_disable_object_checks(self):
        body = handoff.render("交接", block("已確認", dec(id="object-81")))
        self.assert_stopped(DecisionAuditIO(body), "object-81", reported=False)

    def test_legacy_strings_allow_close_with_valid_object(self):
        io = DecisionAuditIO(handoff.render("交接", block("已確認", dec())), comment_for(dec()))
        result = lead.close_team(7, io, "merged", 12, "abc1234", False)
        self.assertEqual(result["status"], "done")
        self.assertIn("cleanup", io.log)

    def test_malformed_decision_comment_cannot_pass_with_marker_alone(self):
        for body in ("[decision:marker-82]", "supervisor 決定（2026-12-03）\n\n[decision:marker-82]"):
            with self.subTest(body=body):
                io = DecisionAuditIO(handoff.render("交接", block(dec(id="marker-82"))), body)
                self.assert_stopped(io, "marker-82", reported=False)

    def test_outbox_decision_passes_audit(self):
        for length in (32, 64):
            with self.subTest(length=length):
                body = comment_for(dec()).rstrip() + f"\n\n<!-- outbox:{'1a' * (length // 2)} -->\n"
                audit = decisions.audit([block(dec())], [body])
                self.assertTrue(audit["complete"], audit)

    def test_outbox_decision_allows_normal_close(self):
        for length in (32, 64):
            with self.subTest(length=length):
                body = comment_for(dec()).rstrip() + f"\n\n<!-- outbox:{'1a' * (length // 2)} -->\n"
                io = DecisionAuditIO(handoff.render("交接", block(dec())), body)
                result = lead.close_team(7, io, "merged", 12, "abc1234", False)
                self.assertEqual(result["status"], "done")
                self.assertEqual(io.log, ["close_agents", "cleanup", "comment"])

    def test_crlf_decision_allows_normal_close(self):
        body = comment_for(dec()).replace("\n", "\r\n")
        io = DecisionAuditIO(handoff.render("交接", block(dec())), body)
        result = lead.close_team(7, io, "merged", 12, "abc1234", False)
        self.assertEqual(result["status"], "done", io.comments)
        self.assertEqual(io.log, ["close_agents", "cleanup", "comment"])

    def test_lead_record_matches_supervisor_decision(self):
        io = lead_io.LeadIO("org/repo", "lead")
        d = dec(by="supervisor")
        with patch.object(io, "comment") as post:
            io.record_decision(7, d)
        body = post.call_args.args[1]
        audit = decisions.audit([block(d)], [body])
        self.assertTrue(audit["complete"], audit)

    def test_bypass_lead_record_does_not_prove_other_deciders(self):
        sender = lead_io.LeadIO("org/repo", "lead")
        with patch.object(sender, "comment") as post:
            sender.record_decision(7, dec(id="lead-93"))
        body = post.call_args.args[1]
        for by in ("admin", "coordinator"):
            with self.subTest(by=by):
                io = DecisionAuditIO(handoff.render("交接", block(dec(id="lead-93", by=by))), body)
                self.assert_stopped(io, "lead-93", reported=False)

    def test_matching_decision_allows_normal_close(self):
        io = DecisionAuditIO(handoff.render("交接", block(dec())), comment_for(dec()))
        result = lead.close_team(7, io, "merged", 12, "abc1234", False)
        self.assertEqual(result["status"], "done")
        self.assertEqual(io.log, ["close_agents", "cleanup", "comment"])


class ClosedUnmergedTest(HookCase):
    def test_closed_unmerged_pr_closes_the_whole_team_in_order_and_is_done_not_blocked(self):
        io = TeamIO(resume=CLOSED_STAGE)
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.log, ["close_agents", "cleanup", "comment"])
        self.assertEqual(io.modes, [("closed", 12)])
        self.assertEqual(io.labels_added(), [])
        self.assertNotIn("verify", io.log)
        self.assertNotIn("merge", io.log)

    def test_record_comment_says_closed_unmerged_and_is_a_valid_handoff(self):
        io = TeamIO(resume=CLOSED_STAGE)
        lead.run_issue(7, io)
        self.assertEqual(handoff.check_comment(io.comments[0]), [])
        self.assertIn("已關閉未合併", io.comments[0])
        self.assertIn("issue team", io.comments[0])

    def test_already_reported_does_not_repost_the_final_comment(self):
        io = TeamIO(resume=dict(CLOSED_STAGE, reported=True))
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertNotIn("comment", io.log)
        self.assertEqual(io.log[:2], ["close_agents", "cleanup"])

    def test_registered_hook_runs_between_closing_agents_and_cleanup(self):
        io = TeamIO(resume=CLOSED_STAGE)
        lead.register_cleanup_hook("docker", lambda issue, io_: io_.log.append(("hook", "docker", issue)))
        lead.run_issue(7, io)
        self.assertEqual(io.log[:3], ["close_agents", ("hook", "docker", 7), "cleanup"])

    def test_hook_failure_stops_before_cleanup_and_escalates(self):
        io = TeamIO(resume=CLOSED_STAGE)
        def boom(issue, io_):
            raise RuntimeError("docker down")
        lead.register_cleanup_hook("docker", boom)
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "blocked")
        self.assertNotIn("cleanup", io.log)
        self.assertIn("docker", io.comments[-1])
        self.assertIn(("label", "ready-for-human"), io.log)

    def test_closing_agents_failure_stops_there_records_and_escalates(self):
        io = TeamIO(resume=CLOSED_STAGE, fail=("close_agents",))
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "blocked")
        self.assertNotIn("cleanup", io.log)
        self.assertIn("i7-codex-builder", io.comments[-1])
        self.assertIn(("label", "ready-for-human"), io.log)
        self.assertFalse([x for x in io.log if isinstance(x, tuple) and x[0] == "notify" and x[1].startswith("done")])

    def test_cleanup_failure_stops_and_escalates_and_rerun_completes_idempotently(self):
        io = TeamIO(resume=CLOSED_STAGE, fail=("cleanup",))
        self.assertEqual(lead.run_issue(7, io)["status"], "blocked")
        io.fail.clear()
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.log.count("close_agents"), 2)

    def test_merge_refused_because_the_pr_was_closed_goes_to_team_close(self):
        io = TeamIO([{"gates_ok": True, "review": "pass"}], merge_exc=lead_io.ClosedUnmergedError(12, "PR #12 已關閉但未合併"))
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.modes, [("closed", 12)])
        self.assertEqual(io.log, ["verify", "merge", "close_agents", "cleanup", "comment"])
        self.assertEqual(io.labels_added(), [])

    def test_other_merge_failures_still_escalate_and_keep_the_team(self):
        io = TeamIO([{"gates_ok": True, "review": "pass"}], merge_exc=lead_io.MergeError("合併被拒"))
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "blocked")
        self.assertNotIn("close_agents", io.log)
        self.assertNotIn("cleanup", io.log)


class MergedAlsoClosesAgentsFirstTest(HookCase):
    def test_merged_pr_closes_agents_then_hooks_then_cleanup(self):
        io = TeamIO(resume=MERGED_STAGE)
        lead.register_cleanup_hook("docker", lambda issue, io_: io_.log.append("hook"))
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.log[:3], ["close_agents", "hook", "cleanup"])
        self.assertEqual(io.modes, [("merged", 12)])

    def test_merged_agent_close_failure_is_recorded_and_the_rest_continues(self):
        io = TeamIO(resume=MERGED_STAGE, fail=("close_agents",))
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(r["incomplete"], ["close_agents"])
        self.assertIn("cleanup", io.log)


class KeptTeamsTest(HookCase):
    def check_kept(self, io, status, label):
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], status)
        self.assertIn(("label", label), io.log)
        self.assertNotIn("close_agents", io.log)
        self.assertNotIn("cleanup", io.log)
        self.assertEqual(io.modes, [])

    def test_blocker_keeps_the_team(self):
        self.check_kept(TeamIO([{"blocker": "缺權限"}]), "blocked", "ready-for-human")

    def test_needs_decision_keeps_the_team(self):
        d = {"kind": "scope", "question": "要不要拆？", "options": ["拆", "不拆"], "recommendation": "拆"}
        self.check_kept(TeamIO([{"decision": d}]), "needs-decision", "needs-decision")

    def test_needs_info_keeps_the_team(self):
        d = {"kind": "seam_change", "question": "Test seams 缺漏", "options": ["補", "略過"], "recommendation": "補"}
        self.check_kept(TeamIO([{"decision": d}]), "needs-decision", "needs-info")

    def test_cross_issue_conflict_keeps_the_team(self):
        self.check_kept(TeamIO([{"conflict": 9}]), "blocked", "needs-decision")

    def test_generic_blocked_stage_still_escalates_and_keeps_the_team(self):
        io = TeamIO(resume={"stage": "blocked", "reason": "同時有兩個未關閉的 PR"})
        self.check_kept(io, "blocked", "ready-for-human")


class AbandonSharedPathTest(HookCase):
    def test_abandon_without_pr_uses_the_same_close_path(self):
        io = TeamIO()
        r = lead.abandon_issue(7, io, "需求取消", None, "", False)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.log, ["close_agents", "cleanup", "comment"])
        self.assertEqual(io.modes, [("abandoned", None)])
        self.assertIn("需求取消", io.comments[0])
        self.assertEqual(handoff.check_comment(io.comments[0]), [])

    def test_abandon_after_closed_pr_records_the_pr(self):
        io = TeamIO()
        lead.abandon_issue(7, io, "改用別的作法", 12, "abc1234", False)
        self.assertEqual(io.modes, [("abandoned", 12)])
        self.assertIn("#12", io.comments[0])

    def test_abandon_and_automatic_path_share_one_function(self):
        self.assertTrue(callable(lead.close_team))
        io_a, io_b = TeamIO(resume=CLOSED_STAGE), TeamIO()
        lead.run_issue(7, io_a)
        lead.abandon_issue(7, io_b, "x", 12, "abc1234", False)
        self.assertEqual(io_a.log, io_b.log)

    def test_abandon_step_failure_stops_and_escalates_without_raising(self):
        io = TeamIO(fail=("cleanup",))
        r = lead.abandon_issue(7, io, "x", None, "", False)
        self.assertEqual(r["status"], "blocked")
        self.assertIn(("label", "ready-for-human"), io.log)

    def test_abandon_unexpected_exception_is_blocked_not_raised(self):
        class Boom(TeamIO):
            def close_agents(self, issue):
                raise ValueError("x")
        r = lead.abandon_issue(7, Boom(), "x", None, "", False, err=_io.StringIO())
        self.assertEqual(r["status"], "blocked")


class LeadIOTest(unittest.TestCase):
    def io(self, comments=()):
        run = FakeRun()
        run.on("gh", "issue", "view", out=json.dumps(list(comments)))
        io = lead_io.LeadIO("org/repo", "lead-acct", run=run)
        self.posted = []
        io.comment = lambda issue, body: self.posted.append(body) or "u"
        return io

    def test_record_abandon_posts_one_record_with_a_marker(self):
        io = self.io()
        self.assertTrue(io.record_abandon(7, "需求取消", None))
        self.assertEqual(len(self.posted), 1)
        self.assertIn(lead_io.abandon_marker("需求取消"), self.posted[0])
        self.assertIn("需求取消", self.posted[0])

    def test_same_reason_is_not_recorded_twice_but_a_new_reason_is(self):
        io = self.io([lead_io.abandon_marker("需求取消")])
        self.assertFalse(io.record_abandon(7, "需求取消", None))
        self.assertEqual(self.posted, [])
        self.assertTrue(io.record_abandon(7, "另一個原因", 12))
        self.assertEqual(len(self.posted), 1)

    def test_merge_seeing_a_closed_pr_raises_the_closed_unmerged_error(self):
        run = FakeRun()
        run.on("gh", "pr", "list", out=json.dumps([{"number": 12, "state": "OPEN", "body": "Closes #7", "headRefOid": "abc", "headRefName": "feat/7-demo"}]))
        run.on("gh", "pr", "view", out=json.dumps({"state": "CLOSED", "headRefOid": "abc"}))
        io = lead_io.LeadIO("org/repo", "lead-acct", run=run, sleep=lambda s: None)
        io.branch = "feat/7-demo"
        with self.assertRaises(lead_io.ClosedUnmergedError) as cm:
            io.merge(7, {"repo": "org/repo", "pr": 12, "base": "agent", "head_sha": "a" * 40})
        self.assertEqual(cm.exception.pr, 12)
        self.assertIsInstance(cm.exception, lead_io.MergeError)

    def test_cleanup_argv_carries_phase_closed_unmerged_and_agents_result(self):
        argv = lead_io.cleanup_argv(7, 0, "o/r", "adm", "<ws>", "feat/7-x", "<p>", "<t>", closed_unmerged=True,
                                    phase="agents", agents_result="<box>/a.json")
        self.assertEqual(argv[argv.index("--pr") + 1], "0")
        self.assertIn("--closed-unmerged", argv)
        self.assertEqual(argv[argv.index("--phase") + 1], "agents")
        self.assertEqual(argv[argv.index("--agents-result") + 1], "<box>/a.json")
        plain = lead_io.cleanup_argv(7, 12, "o/r", "adm", "<ws>", "feat/7-x", "<p>", "<t>")
        self.assertNotIn("--closed-unmerged", plain)
        self.assertNotIn("--phase", plain)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def mk(self, pr=None, comments=(), results=None, **kw):
        io = ResumeIOForRunner(pr, comments)
        r, drive, cmds = make(self.d.name, io=io, **kw)
        calls = []
        script = list(results or [])

        def sh(argv, timeout=None):
            calls.append(list(argv))
            if "cleanup.py" in " ".join(argv):
                return script.pop(0) if script else (0, "")
            return 0, ""
        r.sh = sh
        return r, io, calls

    @staticmethod
    def cleanup_calls(calls):
        return [c for c in calls if any(x.endswith("cleanup.py") for x in c)]

    def test_closed_unmerged_stage_sets_closed_mode(self):
        r, io, calls = self.mk(dict(OPEN, state="CLOSED"), [_comment(_block("builder", "build"))])
        self.assertEqual(r.resume_state(7)["stage"], "closed")
        r.close_agents(7)
        c = self.cleanup_calls(calls)[0]
        self.assertIn("--closed-unmerged", c)
        self.assertEqual(c[c.index("--phase") + 1], "agents")
        self.assertEqual(c[c.index("--pr") + 1], "12")

    def test_merged_stage_never_passes_closed_unmerged(self):
        r, io, calls = self.mk(dict(OPEN, state="MERGED"), [_comment(_block("builder", "build"))])
        r.resume_state(7)
        r.close_agents(7)
        self.assertNotIn("--closed-unmerged", self.cleanup_calls(calls)[0])

    def test_residual_agents_are_retried_once_then_recorded(self):
        r, io, calls = self.mk(dict(OPEN, state="CLOSED"), [_comment(_block("builder", "build"))],
                               results=[(1, json.dumps({"residual": ["i7-codex-builder"]})), (1, json.dumps({"residual": ["i7-codex-builder"]}))])
        r.resume_state(7)
        with self.assertRaises(lead_io.GhError) as cm:
            r.close_agents(7)
        self.assertEqual(len(self.cleanup_calls(calls)), 2)
        self.assertIn("i7-codex-builder", str(cm.exception))

    def test_retry_that_clears_the_residual_succeeds(self):
        r, io, calls = self.mk(dict(OPEN, state="CLOSED"), [_comment(_block("builder", "build"))], results=[(1, json.dumps({"residual": ["i7-codex-builder"]})), (0, "")])
        r.resume_state(7)
        r.close_agents(7)
        self.assertEqual(len(self.cleanup_calls(calls)), 2)

    def test_refused_plan_is_not_retried_and_explains(self):
        refused = json.dumps({"allowed": False, "reason": "PR 已關閉未合併，但不符合清理條件：worktree 有未提交內容"})
        r, io, calls = self.mk(dict(OPEN, state="CLOSED"), [_comment(_block("builder", "build"))], results=[(1, refused)])
        r.resume_state(7)
        with self.assertRaises(lead_io.GhError) as cm:
            r.close_agents(7)
        self.assertEqual(len(self.cleanup_calls(calls)), 1)
        self.assertIn("未提交", str(cm.exception))

    def test_cleanup_runs_the_rest_phase_with_the_shared_agents_result(self):
        r, io, calls = self.mk(dict(OPEN, state="CLOSED"), [_comment(_block("builder", "build"))])
        r.resume_state(7)
        r.close_agents(7)
        r.cleanup(7)
        a, b = self.cleanup_calls(calls)
        self.assertEqual(b[b.index("--phase") + 1], "rest")
        self.assertEqual(a[a.index("--agents-result") + 1], b[b.index("--agents-result") + 1])
        self.assertIn("--closed-unmerged", b)

    def test_begin_close_abandoned_without_pr_allows_cleanup_with_pr_zero(self):
        r, io, calls = self.mk()
        r.begin_close("abandoned", None)
        r.close_agents(7)
        r.cleanup(7)
        for c in self.cleanup_calls(calls):
            self.assertEqual(c[c.index("--pr") + 1], "0")
            self.assertIn("--closed-unmerged", c)

    def test_without_a_pr_and_without_abandon_cleanup_is_still_refused(self):
        r, io, calls = self.mk()
        with self.assertRaises(RuntimeError):
            r.close_agents(7)

    def test_abandon_state_accepts_no_pr_and_closed_unmerged_only(self):
        r, io, _ = self.mk()
        self.assertEqual(r.abandon_state(7), (None, ""))
        r, io, _ = self.mk(dict(OPEN, state="CLOSED"))
        self.assertEqual(r.abandon_state(7), (12, "abc1234def56"))

    def test_abandon_state_refuses_open_and_merged_with_the_reason(self):
        for state, word in (("OPEN", "開著"), ("MERGED", "已合併")):
            r, io, _ = self.mk(dict(OPEN, state=state))
            with self.assertRaises(lead_io.GhError) as cm:
                r.abandon_state(7)
            self.assertIn(word, str(cm.exception))
            self.assertIn("#12", str(cm.exception))

    def test_abandon_state_refuses_when_several_prs_are_open(self):
        class Many(ResumeIOForRunner):
            def pr_state(self, issue):
                raise lead_io.MergeError("issue #7 同時有 2 個未關閉的 PR，無法判定續跑位置")
        io = Many()
        r, drive, cmds = make(self.d.name, io=io)
        with self.assertRaises(lead_io.GhError):
            r.abandon_state(7)

    def test_abandon_state_reads_recorded_ignores_so_an_ignored_pr_counts_as_none(self):
        r, io, _ = self.mk(None, ["<!-- herdr-tracks:ignore-pr:194 -->"])
        self.assertEqual(r.abandon_state(7), (None, ""))
        self.assertIn(194, io.ignore_prs)

    def test_reported_flag_comes_from_an_ok_report_handoff(self):
        r, io, _ = self.mk(None, [_comment(_block(lead.ROLE, "report"))])
        self.assertTrue(r.already_reported(7))
        r, io, _ = self.mk(None, [_comment(_block(lead.ROLE, "report", status="blocked"))])
        self.assertFalse(r.already_reported(7))


CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[workspace]\ndefault_branch="agent"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


class AbandonCliTest(unittest.TestCase):
    def go(self, prs, comments=(), extra=("--abandon", "需求取消")):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        cfg = os.path.join(tmp, "c.toml")
        open(cfg, "w", encoding="utf-8").write(CFG)
        ws = os.path.join(tmp, "p_ws")
        complete_marker(ws, lint_since=None)
        run = FakeRun()
        run.on("gh", "pr", "list", out=json.dumps(prs))
        run.on("gh", "issue", "view", out=json.dumps(list(comments)))
        bodies, sh_calls = [], []

        class CapIO(lead_io.LeadIO):
            def comment(self, issue, body):
                bodies.append(body)
                return "https://example.invalid/o/r/issues/7#issuecomment-1"

        def sh(argv, timeout=None):
            sh_calls.append(list(argv))
            return 0, ""
        saved = lead_run.lead_io.LeadIO, lead_run._default_sh
        lead_run.lead_io.LeadIO = lambda repo, user, box=None: CapIO(repo, user, run=run, box=box)
        lead_run._default_sh = sh
        out = _io.StringIO()
        try:
            with redirect_stdout(out):
                rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo", "--ws", ws, "--cwd", tmp, *extra])
        finally:
            lead_run.lead_io.LeadIO, lead_run._default_sh = saved
        self.out = out.getvalue()
        return rc, bodies, sh_calls

    @staticmethod
    def pr(state, n=12):
        return {"number": n, "state": state, "body": "Closes #7", "headRefOid": "abc1234def5678", "headRefName": "feat/7-demo"}

    def cleanup_calls(self, sh_calls):
        return [c for c in sh_calls if any(x.endswith("cleanup.py") for x in c)]

    def test_abandon_without_a_pr_records_then_closes_agents_then_cleans_and_is_done(self):
        rc, bodies, sh = self.go([])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(self.out.strip().splitlines()[-1])["status"], "done")
        phases = [c[c.index("--phase") + 1] for c in self.cleanup_calls(sh)]
        self.assertEqual(phases, ["agents", "rest"])
        for c in self.cleanup_calls(sh):
            self.assertEqual(c[c.index("--pr") + 1], "0")
            self.assertIn("--closed-unmerged", c)
        self.assertIn(lead_io.abandon_marker("需求取消"), bodies[0])
        self.assertEqual(len([b for b in bodies if lead_io.abandon_marker("需求取消") in b]), 1)

    def test_abandon_after_a_closed_pr_passes_the_pr_number(self):
        rc, bodies, sh = self.go([self.pr("CLOSED")])
        self.assertEqual(rc, 0)
        self.assertEqual(self.cleanup_calls(sh)[0][self.cleanup_calls(sh)[0].index("--pr") + 1], "12")

    def test_open_pr_is_refused_with_the_reason_and_nothing_is_touched(self):
        rc, bodies, sh = self.go([self.pr("OPEN")])
        self.assertEqual(rc, 1)
        self.assertIn("開著", self.out)
        self.assertEqual(bodies, [])
        self.assertEqual(sh, [])

    def test_merged_pr_is_refused_with_the_reason_and_nothing_is_touched(self):
        rc, bodies, sh = self.go([self.pr("MERGED")])
        self.assertEqual(rc, 1)
        self.assertIn("已合併", self.out)
        self.assertEqual(bodies, [])
        self.assertEqual(sh, [])

    def test_rerun_does_not_duplicate_the_abandon_record(self):
        rc, bodies, sh = self.go([], comments=[lead_io.abandon_marker("需求取消")])
        self.assertEqual(rc, 0)
        self.assertEqual([b for b in bodies if lead_io.abandon_marker("需求取消") in b], [])
        self.assertEqual(len(self.cleanup_calls(sh)), 2)

    def test_empty_reason_is_refused(self):
        rc, bodies, sh = self.go([], extra=("--abandon", "  "))
        self.assertEqual(rc, 1)
        self.assertEqual(sh, [])

    def test_dry_run_only_prints_the_plan(self):
        rc, bodies, sh = self.go([], extra=("--abandon", "需求取消", "--dry-run"))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(self.out)["abandon"], "需求取消")
        self.assertEqual((bodies, sh), ([], []))


class CoordinatorCommandTest(unittest.TestCase):
    def test_lead_run_command_can_carry_the_abandon_reason_quoted(self):
        cmd = coordinator.lead_run_command("/c.toml", 7, "demo", "/w/p_ws", "/w/p_ws/src", abandon="需求 取消; rm -rf /")
        self.assertIn("--abandon '需求 取消; rm -rf /'", cmd)
        self.assertNotIn("--abandon", coordinator.lead_run_command("/c.toml", 7, "demo", "/w/p_ws", "/w/p_ws/src"))


if __name__ == "__main__":
    unittest.main()
