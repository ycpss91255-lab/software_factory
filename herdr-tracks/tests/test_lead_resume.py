import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

import _paths  # noqa: F401
import handoff  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
from test_lead import BAD, CMT, OK, URL, FakeIO as LeadFakeIO  # noqa: E402
from test_lead_io import FakeRun, mk  # noqa: E402
from test_lead_run import FakeIO as RunFakeIO, finding, make, ok  # noqa: E402


class ResumeIO(LeadFakeIO):
    def __init__(self, results, resume=None, rounds=0):
        super().__init__(results)
        self.resume, self.rounds = resume, rounds

    def resume_state(self, issue):
        return self.resume

    def fix_rounds(self, issue):
        return self.rounds


class FailingCleanup(ResumeIO):
    def cleanup(self, issue):
        self.log.append("cleanup")
        raise RuntimeError("remove failed")


class FailingComment(ResumeIO):
    def comment(self, issue, body):
        self.log.append("comment")
        raise lead_io.GhError("comment failed")


MERGED = {"stage": "wrapup", "pr": 12, "head_sha": "abc1234", "reported": False}


class WrapupTest(unittest.TestCase):
    def test_merged_pr_only_wraps_up(self):
        io = ResumeIO([], resume=MERGED)
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.log, ["cleanup", "comment"])
        self.assertNotIn("verify", io.log)
        self.assertNotIn("merge", io.log)
        self.assertNotIn("fix", [x[0] if isinstance(x, tuple) else x for x in io.log])
        self.assertEqual(handoff.check_comment(io.comments[0]), [])

    def test_cleanup_failure_after_resume_is_recorded_and_escalated_not_done(self):
        io = FailingCleanup([], resume=MERGED)
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "blocked")
        self.assertIn("未完成", io.comments[0])
        self.assertIn("cleanup", io.comments[0])
        self.assertFalse(handoff.is_final(handoff.parse(io.comments[0])))
        self.assertEqual([x for x in io.log if isinstance(x, tuple) and x[0] == "label"], [("label", "ready-for-human")])

    def test_cleanup_failure_right_after_merge_is_escalated_without_merging_again(self):
        io = FailingCleanup([OK])
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "blocked")
        self.assertEqual(io.log.count("merge"), 1)
        self.assertIn("未完成", io.comments[0])
        self.assertIn("不會再合併", io.comments[0])
        self.assertEqual([x for x in io.log if isinstance(x, tuple) and x[0] == "label"], [("label", "ready-for-human")])

    def test_comment_failure_still_reports_done_with_issue_url(self):
        io = FailingComment([], resume=MERGED)
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(r["incomplete"], ["comment"])
        self.assertTrue(r["report"].endswith(URL))
        self.assertFalse([x for x in io.log if isinstance(x, tuple) and x[0] == "notify"])

    def test_already_reported_does_not_comment_again(self):
        io = ResumeIO([], resume=dict(MERGED, reported=True))
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertNotIn("comment", io.log)
        self.assertFalse([x for x in io.log if isinstance(x, tuple) and x[0] == "notify"])
        self.assertNotIn("merge", io.log)

    def test_notify_is_never_called_even_if_io_offers_it(self):
        class IO(ResumeIO):
            def notify(self, line):
                raise AssertionError("lead 不回傳 coordinator")
        r = lead.run_issue(7, IO([], resume=MERGED))
        self.assertEqual(r["status"], "done")
        self.assertNotIn("incomplete", r)


class ResumeStageTest(unittest.TestCase):
    def test_closed_unmerged_pr_escalates_as_unrecoverable(self):
        io = ResumeIO([], resume={"stage": "blocked", "reason": "PR #12 已關閉但未合併"})
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "blocked")
        self.assertIn(("label", "ready-for-human"), io.log)
        self.assertNotIn("verify", io.log)
        self.assertIn("已關閉", io.comments[-1])

    def test_verify_stage_runs_normally(self):
        io = ResumeIO([OK], resume={"stage": "verify"})
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.log[:2], ["verify", "merge"])

    def test_prior_fix_rounds_count_toward_the_limit(self):
        io = ResumeIO([BAD], resume={"stage": "verify"}, rounds=2)
        r = lead.run_issue(7, io, max_failures=2)
        self.assertEqual(r["status"], "blocked")
        self.assertEqual([x for x in io.log if isinstance(x, tuple) and x[0] == "fix"], [])
        self.assertNotIn("merge", io.log)

    def test_io_without_resume_hooks_behaves_as_before(self):
        io = LeadFakeIO([OK])
        self.assertEqual(lead.run_issue(7, io)["status"], "done")


def _block(role, phase, status="ok", pr=12):
    return {"phase": phase, "role": role, "issue": 7, "pr": pr, "head_sha": "abc1234", "status": status,
            "decisions": [], "blockers": [], "next": "無", "task_hash": ""}


def _comment(block):
    return handoff.render("交接", block)


class ResumeIOForRunner(RunFakeIO):
    def __init__(self, pr=None, comments=()):
        super().__init__()
        self.pr, self.comment_bodies = pr, list(comments)

    def pr_state(self, issue):
        return self.pr

    def ignored_on_branch(self, issue):
        return set()

    def issue_comments(self, issue):
        return self.comment_bodies


OPEN = {"number": 12, "state": "OPEN", "headRefOid": "abc1234def5678"}


class RunnerResumeTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def mk(self, pr=None, comments=(), **kw):
        io = ResumeIOForRunner(pr, comments)
        r, drive, cmds = make(self.d.name, io=io, **kw)
        return r, drive, cmds, io

    def test_no_pr_starts_from_the_beginning(self):
        r, *_ = self.mk()
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertFalse(r.ctx["built"])

    def test_open_pr_without_builder_handoff_starts_from_the_beginning(self):
        r, *_ = self.mk(OPEN)
        self.assertEqual(r.resume_state(7)["stage"], "start")
        self.assertFalse(r.ctx["built"])

    def test_handoff_from_another_role_does_not_count_as_builder_done(self):
        r, *_ = self.mk(OPEN, [_comment(_block("reviewer", "review"))])
        self.assertEqual(r.resume_state(7)["stage"], "start")

    def test_failed_builder_handoff_does_not_count(self):
        r, *_ = self.mk(OPEN, [_comment(_block("builder", "build", status="blocked"))])
        self.assertEqual(r.resume_state(7)["stage"], "start")

    def test_builder_done_and_open_pr_resumes_at_verify(self):
        r, *_ = self.mk(OPEN, [_comment(_block("builder", "build"))])
        st = r.resume_state(7)
        self.assertEqual(st["stage"], "verify")
        self.assertTrue(r.ctx["built"])
        self.assertEqual(r.ctx["pr"], 12)

    def test_verify_after_resume_never_starts_the_builder(self):
        r, drive, cmds, io = self.mk(OPEN, [_comment(_block("builder", "build"))])
        r.resume_state(7)
        drive.on("review-spec", ok(finding("spec")))
        drive.on("review-standards", ok(finding("standards")))
        drive.on("tester", ok(finding("tester")))
        r.verify(7)
        names = [c[c.index("--name") + 1] for c in drive.calls]
        self.assertTrue(names)
        self.assertFalse([n for n in names if n.endswith("-builder")], names)
        self.assertFalse([c for c in cmds if "worktree-add" in " ".join(c)])

    def test_merged_pr_resumes_at_wrapup_and_remembers_the_pr(self):
        merged = dict(OPEN, state="MERGED")
        r, *_ = self.mk(merged, [_comment(_block("builder", "build"))])
        st = r.resume_state(7)
        self.assertEqual(st, {"stage": "wrapup", "pr": 12, "head_sha": "abc1234def56", "reported": False})
        self.assertEqual(r.ctx["pr"], 12)

    def test_final_report_handoff_marks_already_reported(self):
        merged = dict(OPEN, state="MERGED")
        r, *_ = self.mk(merged, [_comment(_block(lead.ROLE, "report"))])
        self.assertTrue(r.resume_state(7)["reported"])

    def test_escalation_report_handoff_is_not_a_final_report(self):
        merged = dict(OPEN, state="MERGED")
        r, *_ = self.mk(merged, [_comment(_block(lead.ROLE, "report", status="blocked"))])
        self.assertFalse(r.resume_state(7)["reported"])

    def test_closed_unmerged_pr_resumes_at_team_close_not_blocked(self):
        r, *_ = self.mk(dict(OPEN, state="CLOSED"), [_comment(_block("builder", "build"))])
        st = r.resume_state(7)
        self.assertEqual(st, {"stage": "closed", "pr": 12, "head_sha": "abc1234def56", "reported": False})
        self.assertEqual(r.ctx["pr"], 12)

    def test_fix_rounds_persist_across_runner_instances(self):
        r, drive, cmds, io = self.mk()
        self.assertEqual(r.fix_rounds(7), 0)
        drive.on("builder", ok(dict(lead_run_good_build())))
        r.fix(7, "缺紅燈證據")
        self.assertEqual(r.fix_rounds(7), 1)
        r2, *_ = self.mk()
        self.assertEqual(r2.fix_rounds(7), 1)

    def test_corrupt_state_file_counts_as_zero_rounds(self):
        r, *_ = self.mk()
        os.makedirs(r.box, exist_ok=True)
        with open(os.path.join(r.box, "lead-7.state.json"), "w", encoding="utf-8") as f:
            f.write("{壞掉")
        self.assertEqual(r.fix_rounds(7), 0)

    def test_fix_task_demands_new_commits_without_rewriting_history(self):
        r, drive, cmds, io = self.mk()
        drive.on("builder", ok(dict(lead_run_good_build())))
        r.fix(7, "缺紅燈證據")
        task = drive.tasks[r.builder_name()][-1]
        self.assertIn("新增 commit", task)
        self.assertIn("force push", task)

    def test_bind_exposes_resume_hooks(self):
        r, *_ = self.mk()
        io = r.bind(RunFakeIO())
        self.assertTrue(callable(io.resume_state))
        self.assertTrue(callable(io.fix_rounds))


def lead_run_good_build():
    import test_lead_run
    return test_lead_run.GOOD_BUILD


class MergedRun(FakeRun):
    def __init__(self, stuck=False):
        super().__init__()
        self.state = "OPEN"
        self.stuck = stuck
        self.events = []
        self.comments = []
        self.posted = []

    def __call__(self, cmd, env=None, stdin=None):
        if cmd[:4] == ["gh", "issue", "comment", "7"]:
            self.posted.append({"author": self.user, "body": stdin, "url": CMT})
        return super().__call__(cmd, env, stdin)

    def final_reports(self):
        return [c for c in self.posted if handoff.is_final(handoff.parse(c["body"]))]

    def reply(self, cmd, env=None):
        if cmd[:4] == ["gh", "issue", "view", "7"]:
            if cmd[-2:] == ["--json", "state"]:
                self.events.append(self.state)
                return 0, json.dumps({"state": self.state})
            if "comments" in cmd:
                return 0, json.dumps(self.comments)
        if cmd[:4] == ["gh", "issue", "close", "7"]:
            self.events.append("close")
            if not self.stuck:
                self.state = "CLOSED"
            return 0, ""
        if cmd[:4] == ["gh", "issue", "comment", "7"]:
            self.events.append("comment")
            return 0, CMT
        return super().reply(cmd, env)


class MergedRerunTest(unittest.TestCase):
    def rerun(self, run, state="MERGED", abandon=None):
        with tempfile.TemporaryDirectory() as tmp:
            forge, _ = mk(run)
            forge.pr_snapshot = RunFakeIO().pr_snapshot
            runner, *_ = make(tmp, io=forge)
            run.on("gh", "pr", "list", out=json.dumps([
                dict(OPEN, state=state, body="Closes #7", headRefName=runner.branch)]))
            err = io.StringIO()
            runner.bind(forge)
            if abandon:
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    lead_run.run_abandon(runner, forge, argparse.Namespace(issue=7, abandon=abandon), runner.box)
                return json.loads(out.getvalue().strip().splitlines()[-1]), err.getvalue()
            result = lead.run_issue_safe(7, forge, err=err)
            return result, err.getvalue()

    def test_merged_rerun_confirms_closure_before_done_and_is_idempotent(self):
        run = MergedRun()
        result, error = self.rerun(run)
        self.assertEqual(result["status"], "done", error)
        self.assertEqual(run.state, "CLOSED")
        self.assertEqual([e for e in run.events if e != "comment"], ["OPEN", "close", "CLOSED"])
        run.comments = [_comment(_block(lead.ROLE, "report"))]
        run.events.clear()
        result, error = self.rerun(run)
        self.assertEqual(result["status"], "done", error)
        self.assertEqual(run.events, ["CLOSED"])

    def test_merged_rerun_reports_both_numbers_when_close_does_not_take_effect(self):
        run = MergedRun(stuck=True)
        result, error = self.rerun(run)
        self.assertNotEqual(result["status"], "done")
        self.assertIn("close", run.events)
        message = error + json.dumps(result, ensure_ascii=False)
        self.assertIn("PR #12", message)
        self.assertIn("issue #7", message)

    def test_merged_rerun_confirms_already_closed_issue_and_only_posts_final_report(self):
        run = MergedRun()
        run.state = "CLOSED"
        result, error = self.rerun(run)
        self.assertEqual(result["status"], "done", error)
        self.assertEqual(run.events, ["CLOSED", "comment"])

    def test_rerun_after_failed_close_only_then_posts_one_final_report(self):
        run = MergedRun(stuck=True)
        self.rerun(run)
        self.assertEqual(run.final_reports(), [])
        run.comments, run.posted, run.stuck = list(run.posted), [], False
        run.events.clear()
        result, error = self.rerun(run)
        self.assertEqual(result["status"], "done", error)
        self.assertEqual(run.events, ["OPEN", "close", "CLOSED", "comment"])
        self.assertEqual(run.posted, run.final_reports())

    def test_unmerged_and_abandoned_wrapup_leave_the_issue_open(self):
        for abandon, comments in ((None, 1), ("需求取消", 2)):
            with self.subTest(abandon=abandon):
                run = MergedRun()
                result, error = self.rerun(run, state="CLOSED", abandon=abandon)
                self.assertEqual(result["status"], "done", error)
                self.assertEqual(run.state, "OPEN")
                self.assertNotIn("close", run.events)
                self.assertEqual(len(run.posted), comments)
                self.assertEqual(len(run.final_reports()), 1)


class LeadIOResumeQueriesTest(unittest.TestCase):
    def test_issue_comments_returns_bodies_oldest_first(self):
        run = FakeRun()
        run.on("gh", "issue", "view", out=json.dumps(["第一則", "第二則"]))
        io, _ = mk(run)
        self.assertEqual(io.issue_comments(7), ["第一則", "第二則"])

    def test_pr_state_none_when_no_pr_mentions_the_issue(self):
        run = FakeRun()
        run.on("gh", "pr", "list", out=json.dumps([{"number": 3, "state": "OPEN", "body": "Closes #8", "headRefOid": "a"}]))
        io, _ = mk(run)
        self.assertIsNone(io.pr_state(7))

    def test_pr_state_returns_the_single_pr_in_any_state(self):
        run = FakeRun()
        run.on("gh", "pr", "list", out=json.dumps([{"number": 3, "state": "MERGED", "body": "Closes #7", "headRefOid": "a"}]))
        io, _ = mk(run)
        self.assertEqual(io.pr_state(7)["state"], "MERGED")

    def test_pr_state_prefers_the_open_pr_over_closed_ones(self):
        run = FakeRun()
        run.on("gh", "pr", "list", out=json.dumps([
            {"number": 3, "state": "CLOSED", "body": "Closes #7", "headRefOid": "a"},
            {"number": 4, "state": "OPEN", "body": "Refs #7", "headRefOid": "b"}]))
        io, _ = mk(run)
        self.assertEqual(io.pr_state(7)["number"], 4)

    def test_pr_state_ambiguous_open_prs_raise(self):
        run = FakeRun()
        run.on("gh", "pr", "list", out=json.dumps([
            {"number": 3, "state": "OPEN", "body": "Closes #7", "headRefOid": "a"},
            {"number": 4, "state": "OPEN", "body": "Closes #7", "headRefOid": "b"}]))
        io, _ = mk(run)
        with self.assertRaises(lead_io.MergeError):
            io.pr_state(7)

    def test_pr_state_uses_stdout_only_and_asks_for_state(self):
        run = FakeRun()
        run.on("gh", "pr", "list", out="[]")
        io, _ = mk(run)
        io.pr_state(7)
        cmd = [c for c in run.cmds() if c[:3] == ["gh", "pr", "list"]][0]
        self.assertIn("number,state,body,headRefOid,headRefName", cmd)
        self.assertIn("all", cmd)


if __name__ == "__main__":
    unittest.main()
