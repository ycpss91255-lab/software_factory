import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import lead
import lead_run
from handoff import check_comment
from init_helpers import complete_marker, dispatched
from test_approve_in_process import ApprovalCase, Screens
from test_lead import FakeIO as LeadFakeIO
from test_lead_exit_codes import exit_rows, read
from test_lead_human_stop import LoginScreens
from test_lead_local_decisions import FormatIO
from test_lead_run import GOOD_BUILD, SNAP, finding, make, ok, unknown_quota
from test_lead_run_sync_limit import BehindIO
from test_review_handoff_gate import GOOD
from test_round_restart_runner import Setup
from test_red_by_tester_chain import CHAIN, WROTE, chain_drive, names, val
from test_session_message import BASE_CFG
from test_stale_verdict import SPEC_FAIL

CAUSE = "交派後 agent 沒有開始動作"
FAILED = (4, {"status": "failed", "error": CAUSE, "screen": ""})
GONE = (4, {"status": "failed", "error": "agent 已不存在"})
REPORTED = r"\n選項\n|決策請求"


class LeadStartFailureTest(unittest.TestCase):
    def test_single_writer_quota_allows_independent_replacement_on_same_task(self):
        self.drive = chain_drive()
        failure = (4, {"status": "failed", "error": "額度已用完"})
        self.drive.on("test-writer", failure, ok(WROTE))
        decision = "依原驗收條件補測啟動失敗"
        self.assertIsNone(lead_run.apply_decision(self.io, 7, decision))
        chain = dict(CHAIN["chain"], test_writers=["claude"])
        first = self.run_team(dict(CHAIN, chain=chain))
        self.assert_local(first)
        self.assertIn("agy", first["detail"])
        self.assertNotIn("codex", first["detail"])
        result = self.run_team(dict(CHAIN, chain=dict(chain, test_writers=["agy"])))
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        writers = [c for c in self.drive.calls if "test-writer" in val(c, "--name")]
        self.assertEqual([val(c, "--kind") for c in writers], ["claude", "agy"])
        for call in writers:
            self.assertIn(decision, self.drive.tasks[val(call, "--name")][0])
        self.assertEqual(self.io.held, set())
        self.assertNotIn("決策請求", "".join(self.io.issue_comments(7)))

    def test_second_writer_quota_replaces_only_that_writer(self):
        self.drive = chain_drive()
        self.drive.on("test-writer", ok(WROTE), (4, {"status": "failed", "error": "額度已用完"}), ok(WROTE))
        first = self.run_team()
        self.assert_local(first)
        self.assertIn("agy", first["detail"])
        self.assertNotIn("codex", first["detail"])
        before = len(self.drive.calls)
        chain = dict(CHAIN["chain"], test_writers=["codex", "agy"])
        result = self.run_team(dict(CHAIN, chain=chain))
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        self.assertEqual(len(set(self.drive.tasks["i7-codex-test-writer"])), 1)
        kinds = [val(c, "--kind") for c in self.drive.calls[before:] if "test-writer" in val(c, "--name")]
        self.assertEqual(kinds[-1], "agy")
        self.assertNotIn("claude", kinds)

    def test_both_vendors_exhausted_report_combined_attempts_and_reasons(self):
        roles = dict(CHAIN["roles"], research="codex")
        reasons = ["額度已用完（每日）", "額度已用完（每週）"]
        for vendor, reason in zip(("claude", "codex"), reasons):
            self.drive.on("tester", (4, {"status": "failed", "error": reason}))
            chain = dict(CHAIN["chain"], acceptance=vendor)
            result = self.run_team(dict(CHAIN, roles=roles, chain=chain))
            if vendor == "claude":
                self.assert_local(result)
        calls = [c for c in self.drive.calls if "tester" in val(c, "--name")]
        self.assertEqual([val(c, "--kind") for c in calls], ["claude", "codex"])
        self.assertIn("needs-coordinator", self.io.held, result)
        body = next((b for b in self.io.issue_comments(7) if "決策請求" in b), "")
        self.assertRegex(body, r"(?<!\d)2\s*次")
        for reason in reasons:
            self.assertIn(reason, body)

    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.io = BehindIO()
        self.io.conflicts = 0
        self.drive = chain_drive()
        self.drive.on("tester", FAILED)

    def run_team(self, resolved=CHAIN):
        runner, _, _ = make(self.tmp, drive=self.drive, io=self.io, resolved=resolved,
                            patch_id_fn=lambda: self.io.head)
        runner.bind(self.io)
        return lead.run_issue(7, self.io, max_failures=1)

    def assert_local(self, result):
        self.assertNotEqual(lead_run.exit_code(result["status"]), 0)
        self.assertEqual(self.io.held, set())
        self.assertNotIn("決策請求", "".join(self.io.issue_comments(7)))
        self.assertNotIn("session_message", result)

    def test_start_failure_stops_for_lead(self):
        result = self.run_team()
        self.assert_local(result)
        detail = json.dumps(result, ensure_ascii=False)
        self.assertIn("tester", detail)
        self.assertIn(CAUSE, detail)
        self.assertRegex(detail, "重跑|重試|重新啟動|retry")
        self.assertRegex(detail, "換|切替|switch|vendor")

    def resume(self, resolved):
        self.assertIsNone(lead_run.apply_decision(self.io, 7, "依原驗收條件繼續"))
        first = self.run_team()
        self.assert_local(first)
        before = names(self.drive)
        self.assertTrue(any("builder" in name for name in before))
        self.assertIn("tester", before[-1])
        failed = before[-1]
        task = self.drive.tasks[failed][-1]
        finished = {name: set(tasks) for name, tasks in self.drive.tasks.items() if name != failed}
        self.drive.on("tester", ok(finding("tester")))
        result = self.run_team(resolved)
        calls = self.drive.calls[len(before):]
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        for name, tasks in finished.items():
            self.assertEqual(set(self.drive.tasks[name]), tasks, name)
        restarted = [call for call in calls if val(call, "--name") not in finished]
        self.assertEqual(len(restarted), 1, names(self.drive))
        self.assertEqual(self.io.held, set())
        self.assertNotIn("決策請求", "".join(self.io.issue_comments(7)))
        return restarted[0], task

    def test_same_decision_retries_only_failed_role(self):
        call, task = self.resume(CHAIN)
        self.assertIn("tester", val(call, "--name"))
        self.assertEqual(val(call, "--kind"), CHAIN["chain"]["acceptance"])
        self.assertEqual(self.drive.tasks[val(call, "--name")][-1], task)

    def test_lead_switches_acceptance_without_new_decision(self):
        alternate = CHAIN["roles"]["research"]
        resolved = dict(CHAIN, chain=dict(CHAIN["chain"], acceptance=alternate))
        call, _ = self.resume(resolved)
        self.assertEqual(val(call, "--kind"), alternate)

    def test_exhausted_only_vendor_reports_attempt_count_and_reason(self):
        reason = "額度已用完"
        self.drive.on("tester", (4, {"status": "failed", "error": reason}))
        roles = dict.fromkeys(CHAIN["roles"], "claude")
        chain = dict.fromkeys(CHAIN["chain"], "claude")
        chain["test_writers"] = ["claude"]
        result = self.run_team(dict(CHAIN, roles=roles, chain=chain))
        attempts = sum("tester" in name for name in names(self.drive))
        self.assertGreater(attempts, 0, result)
        self.assertIn("needs-coordinator", self.io.held)
        body = next((b for b in self.io.issue_comments(7) if "決策請求" in b and reason in b), "")
        self.assertIn(reason, body)
        self.assertRegex(body, rf"(?<!\d){attempts}\s*次")

    def test_report_counts_start_retries_before_exhaustion(self):
        reason = "額度已用完"
        self.drive.on("tester", FAILED, FAILED, (4, {"status": "failed", "error": reason}))
        roles = dict.fromkeys(CHAIN["roles"], "claude")
        chain = dict(dict.fromkeys(CHAIN["chain"], "claude"), test_writers=["claude"])
        self.run_team(dict(CHAIN, roles=roles, chain=chain))
        self.assertEqual(sum("tester" in name for name in names(self.drive)), 3)
        body = next((b for b in self.io.issue_comments(7) if "決策請求" in b), "")
        self.assertIn(reason, body)
        self.assertRegex(body, r"(?<!\d)3\s*次")

    def test_exhaustion_report_has_a_valid_handoff_block(self):
        reason = "額度已用完"
        self.drive.on("tester", (4, {"status": "failed", "error": reason}))
        roles = dict.fromkeys(CHAIN["roles"], "claude")
        chain = dict(dict.fromkeys(CHAIN["chain"], "claude"), test_writers=["claude"])
        self.run_team(dict(CHAIN, roles=roles, chain=chain))
        body = next((b for b in self.io.issue_comments(7) if "決策請求" in b), "")
        self.assertIn(reason, body)
        self.assertEqual(check_comment(body), [])

    def test_exhausted_vendor_stops_for_lead_when_another_is_configured(self):
        reason = "額度已用完"
        self.drive.on("tester", (4, {"status": "failed", "error": reason}))
        result = self.run_team()
        self.assert_local(result)
        self.assertIn(reason, json.dumps(result, ensure_ascii=False))

    def test_restart_agent_list_failure_names_and_records_the_current_role(self):
        team = Setup()
        team.r.verify(7)
        team.r.fix(7, "x")
        team.fh.fail.add("agent list")
        stopped = team.r.verify(7)
        self.assertEqual(stopped["reason"], "start_failed")
        self.assertIn("boom", stopped["blocker"])
        state = json.loads((Path(team.box) / "lead-7.state.json").read_text(encoding="utf-8"))
        with self.subTest("message"):
            self.assertIn("reviewer-spec", stopped["blocker"])
        with self.subTest("record"):
            self.assertIn("reviewer-spec", state.get("start_failures", {}))

    def test_restart_agent_list_failure_on_a_later_role_names_that_role(self):
        for role, name in (("reviewer-standards", "i7-claude-review-standards"), ("tester", "i7-claude-tester")):
            team = Setup()
            team.fh.fail.add("pane close")
            team.r.verify(7)
            team.r.fix(7, "x")
            team.fh.fail.remove("pane close")
            pane, close = team.agent(name)["pane_id"], team.fh._close

            def fail_after_closing(closed):
                close(closed)
                if closed == pane:
                    team.fh.fail.add("agent list")

            with mock.patch.object(team.fh, "_close", fail_after_closing):
                stopped = team.r.verify(7)
            self.assertEqual(stopped["reason"], "start_failed")
            self.assertIn("boom", stopped["blocker"])
            state = json.loads((Path(team.box) / "lead-7.state.json").read_text(encoding="utf-8"))
            with self.subTest("message", role=role):
                self.assertIn(role, stopped["blocker"])
                self.assertNotIn("reviewer-spec", stopped["blocker"])
            with self.subTest("record", role=role):
                self.assertEqual(list(state.get("start_failures", {})), [role])

    def test_round_restart_returns_to_lead_and_can_resume(self):
        team = Setup()
        team.fh.fail.add("pane close")
        team.r.verify(7)
        team.r.fix(7, "x")
        io = LeadFakeIO([])
        io.verify = team.r.verify
        stopped = lead.run_issue(7, io)
        self.assertNotEqual(lead_run.exit_code(stopped["status"]), 0)
        self.assertEqual([entry for entry in io.log if entry[0] == "label"], [])
        self.assertNotIn("決策請求", "".join(io.comments))
        detail = json.dumps(stopped, ensure_ascii=False)
        self.assertIn("舊 agent 關不掉", detail)
        self.assertRegex(detail, "spec|standards|tester")
        self.assertRegex(detail, "重跑|重試|重新啟動|retry")
        team.fh.fail.clear()
        self.assertEqual(lead.run_issue(7, io)["status"], "done")

    def test_reviewer_carried_over_from_an_earlier_round_is_escalated(self):
        for case in ("session", "start time"):
            with self.subTest(case=case):
                team = Setup()
                team.r.verify(7)
                old = team.drive.launched["i7-claude-review-spec"]["agent_session"]
                team.r.fix(7, "x")
                changes = {"agent_session": old} if case == "session" else {"started_at": 1.0}

                def carry_over(name):
                    if name == "i7-claude-review-spec-r2":
                        team.agent(name).update(changes)

                team.drive.after_start = carry_over
                io = LeadFakeIO([])
                io.verify = team.r.verify
                result = lead.run_issue(7, io)
                self.assertEqual(result["status"], "blocked")
                self.assertIn(("label", "needs-coordinator"), io.log, result)
                self.assertRegex("".join(io.comments), "spec-r2.*沿用了")

    def test_builder_failure_during_fix_or_sync_stops_for_lead(self):
        for stage in ("fix", "sync"):
            with self.subTest(stage=stage):
                self.setUp()
                self.drive = chain_drive([ok(GOOD_BUILD), GONE])
                if stage == "fix":
                    self.drive.on("review-spec", ok(SPEC_FAIL), ok(finding("spec")))
                else:
                    self.io.conflicts = 1
                heads = iter("bcdef")

                def dispatch(argv):
                    response = self.drive(argv)
                    if "builder" in val(argv, "--name") and response[0] == 0:
                        self.io.head = next(heads) * 40
                    return response

                def run():
                    runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=CHAIN,
                                        patch_id_fn=lambda: self.io.head)
                    runner.bind(self.io)
                    return lead.run_issue(7, self.io, max_failures=3)

                stopped = run()
                self.assert_local(stopped)
                detail = json.dumps(stopped, ensure_ascii=False)
                self.assertIn("builder", detail)
                self.assertIn("agent 已不存在", detail)
                before = names(self.drive)
                builder = before[-1]
                self.assertIn("builder", builder)
                task = self.drive.tasks[builder][-1]
                self.drive.on("builder", ok(GOOD_BUILD))
                result = run()
                self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
                self.assertEqual(names(self.drive)[len(before)], builder)
                self.assertEqual(self.drive.tasks[builder][before.count(builder)], task)


    def test_reviewer_failure_during_handoff_correction_stops_for_lead(self):
        self.io = FormatIO()
        self.io.body_at_limit = SNAP["body"]
        self.io.redone = dict(GOOD, task_hash="spec-r1")
        self.drive = chain_drive()
        self.drive.on("review-spec", ok(SPEC_FAIL), GONE)
        heads = iter("bc")
        inner = self.drive

        def dispatch(argv):
            response = inner(argv)
            if "builder" in val(argv, "--name"):
                self.io.head = next(heads) * 40
            return response

        def run():
            runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=CHAIN,
                                patch_id_fn=lambda: self.io.head)
            runner.bind(self.io)
            return lead.run_issue(7, self.io, max_failures=3)

        stopped = run()
        self.assertIn("handoff_schema", inner.tasks[names(inner)[-1]][-1])
        self.assert_local(stopped)
        detail = json.dumps(stopped, ensure_ascii=False)
        self.assertRegex(detail, "review(?:er)?-spec|spec-r1")
        self.assertIn("agent 已不存在", detail)


class StartFailedScreens(Screens):
    def drive(self, argv):
        if val(argv, "--name").endswith("-builder"):
            return GONE[0], json.dumps(GONE[1])
        return super().drive(argv)


class LeadCommandStartFailureTest(ApprovalCase):
    flags = ["--no-behavior"]

    def start_failure(self, role, **records):
        self.tmp = self.scenario({})
        for key, value in records.items():
            path = Path(self.tmp, "p_ws/.herdr-tracks/settings", f"role_{key}.json")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(dict(key=f"role_{key}", value=value)))
        self.calls, self.failing, drive = [], {role}, self.screen.drive

        def dispatch(argv):
            name = val(argv, "--name").split("-", 2)[2]
            self.calls.append((name, val(argv, "--kind")))
            if name in self.failing:
                self.failing.remove(name)
                return GONE[0], json.dumps(GONE[1])
            return drive(argv)

        self.screen.drive = dispatch
        rc, result = self.cli(self.tmp)
        self.assertEqual((rc, result.get("reason")), (2, "start_failed"), result)
        self.assertEqual(self.calls[-1][0], role)
        self.config = Path(self.tmp, "c.toml").read_text()
        return result

    def rerun(self, **roles):
        table, rest = self.config.split("[forge]", 1)
        for key, value in roles.items():
            lines = [line for line in table.splitlines() if not line.startswith(f"{key}=")]
            lines.insert(lines.index("[roles]") + 1, f'{key}="{value}"')
            table = "\n".join(lines) + "\n"
        cfg = Path(self.tmp, "c.toml")
        cfg.write_text(table + "[forge]" + rest)
        before, out = len(self.calls), io.StringIO()
        args = ["--config", str(cfg), "--issue", "7", "--slug", "demo", "--ws", str(Path(self.tmp, "p_ws")),
                "--cwd", self.tmp, "--box", str(Path(self.tmp, "box")), *self.flags]
        dispatched(self, args, home=str(Path(self.tmp, "home")))
        with mock.patch("subprocess.run", self.screen.run), mock.patch("time.sleep", self.wait), redirect_stdout(out):
            rc = lead_run.main(args, home=str(Path(self.tmp, "home")))
        return rc, out.getvalue(), self.calls[before:]

    def test_cli_switches_failed_test_writer_with_init_record(self):
        self.tmp = self.scenario({})
        self.screen.repo = "o/r"
        ws, home = Path(self.tmp, "p_ws"), str(Path(self.tmp, "home"))
        complete_marker(str(ws), home=home)
        unknown_quota(str(ws))
        record = ws / ".herdr-tracks/settings/role_test_writers.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        original = json.dumps(dict(key="role_test_writers", value="claude"))
        record.write_text(original)
        self.config = BASE_CFG % 'test_writers=["claude"]\ncode_review="codex"\n[workspace]\ndefault_branch="agent"\n'
        self.calls, self.flags, drive = [], [], self.screen.drive

        def dispatch(argv):
            role = val(argv, "--name").split("-", 2)[2]
            self.calls.append((role, val(argv, "--kind")))
            if role != "test-writer":
                return drive(argv)
            rc, data = GONE if val(argv, "--kind") == "claude" else ok(WROTE)
            return rc, json.dumps(data)

        self.screen.drive = dispatch
        rc, out, calls = self.rerun()
        self.assertEqual((rc, calls), (2, [("test-writer", "claude")]), out)
        self.assertIn("start_failed", out)
        self.config = self.config.replace('test_writers=["claude"]', 'test_writers=["agy"]')
        rc, out, calls = self.rerun()
        self.assertEqual(calls[:2], [("test-writer", "agy"), ("builder", "codex")], out)
        self.assertEqual(record.read_text(), original)

    def test_cli_reviewer_switch_without_init_record_reuses_finished_review(self):
        self.start_failure("review-standards")
        self.assertIn(("review-spec", "codex"), self.calls)
        rc, out, calls = self.rerun(code_review="claude")
        self.assertEqual(rc, 0, out)
        self.assertIn(("review-standards", "claude"), calls)
        self.assertNotIn(("review-spec", "claude"), calls)

    def test_cli_reuses_switched_acceptance_result_after_a_later_failure(self):
        self.start_failure("tester", acceptance="claude")
        self.failing.add("review-final")
        rc, out, calls = self.rerun(acceptance="agy")
        self.assertEqual(rc, 2, out)
        self.assertEqual([role for role, _ in calls[-2:]], ["tester", "review-final"])
        self.assertIn(("tester", "agy"), calls)
        rc, out, calls = self.rerun()
        self.assertEqual(rc, 0, out)
        self.assertNotIn(("tester", "claude"), calls)

    def test_cli_same_command_retries_a_switched_vendor_that_also_failed(self):
        self.start_failure("tester", acceptance="claude")
        self.failing.add("tester")
        rc, out, calls = self.rerun(acceptance="agy")
        self.assertEqual((rc, calls[-1]), (2, ("tester", "agy")), out)
        self.assertIn("重跑", out)
        rc, out, calls = self.rerun(acceptance="agy")
        self.assertEqual(rc, 0, out)
        self.assertIn(("tester", "agy"), calls)
        self.assertNotIn(("tester", "claude"), calls)

    def test_cli_same_command_continues_after_the_switched_role_finished(self):
        self.start_failure("tester", acceptance="claude")
        self.failing.add("review-final")
        rc, out, calls = self.rerun(acceptance="agy")
        self.assertEqual((rc, calls[-1]), (2, ("review-final", "claude")), out)
        rc, out, calls = self.rerun(acceptance="agy")
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls[-1], ("review-final", "claude"))
        self.assertNotIn(("tester", "claude"), calls)

    def test_cli_switches_vendor_after_round_restart_failure_with_init_record(self):
        self.tmp = self.scenario({})
        record = Path(self.tmp, "p_ws/.herdr-tracks/settings/role_acceptance.json")
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps(dict(key="role_acceptance", value="claude")))
        self.screen.add_agent("i7-claude-tester", self.screen.add_tab("i7")[1])
        self.screen.fail.add("pane close")
        self.calls, drive = [], self.screen.drive

        def dispatch(argv):
            self.calls.append((val(argv, "--name").split("-", 2)[2], val(argv, "--kind")))
            return drive(argv)

        self.screen.drive = dispatch
        rc, result = self.cli(self.tmp)
        self.assertEqual((rc, result.get("reason")), (2, "start_failed"), result)
        self.assertIn("舊 agent 關不掉", result["detail"])
        self.assertNotIn("tester", [role for role, _ in self.calls])
        self.screen.fail.clear()
        self.config = Path(self.tmp, "c.toml").read_text()
        rc, out, calls = self.rerun(acceptance="agy")
        self.assertEqual(rc, 0, out)
        self.assertIn(("tester", "agy"), calls)
        self.assertNotIn(("tester", "claude"), calls)
        self.assertIn("agy", result["detail"])

    def test_cli_switches_failed_final_reviewer_with_init_record(self):
        self.start_failure("review-final", final_review="claude")
        rc, out, calls = self.rerun(final_review="agy")
        self.assertEqual(rc, 0, out)
        self.assertIn(("review-final", "agy"), calls)
        self.assertNotIn(("review-final", "claude"), calls)
        self.assertLessEqual(set(calls) - {("review-final", "agy")}, set(self.calls[:-len(calls)]))

    def test_cli_suggests_only_vendors_that_keep_final_review_independent(self):
        for role, usable, conflicting in (("builder", "agy", "claude"), ("review-final", "agy", "codex")):
            with self.subTest(role=role):
                detail = self.start_failure(role)["detail"]
                self.assertIn(usable, detail)
                self.assertNotIn(conflicting, detail)

    def test_cli_switches_failed_reviewer_with_init_record(self):
        tmp = self.scenario({})
        ws = Path(tmp, "p_ws")
        record = ws / ".herdr-tracks/settings/role_code_review.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        original = json.dumps(dict(key="role_code_review", value="codex"))
        record.write_text(original)
        calls = []
        drive = self.screen.drive

        def dispatch(argv):
            role = val(argv, "--name").split("-", 2)[2]
            calls.append((role, val(argv, "--kind")))
            if calls[-1] == ("review-standards", "codex"):
                return GONE[0], json.dumps(GONE[1])
            return drive(argv)

        self.screen.drive = dispatch
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 2, result)
        self.assertEqual(result.get("reason"), "start_failed", result)
        self.assertIn("claude", json.dumps(result, ensure_ascii=False))
        self.assertIn(("review-spec", "codex"), calls)
        self.assertIn(("review-standards", "codex"), calls)
        before = len(calls)
        cfg = Path(tmp, "c.toml")
        cfg.write_text(cfg.read_text().replace('code_review="codex"', 'code_review="claude"'))
        args = ["--config", str(cfg), "--issue", "7", "--slug", "demo", "--ws", str(ws),
                "--cwd", tmp, "--box", str(Path(tmp, "box")), "--no-behavior"]
        out = io.StringIO()
        with mock.patch("subprocess.run", self.screen.run), mock.patch("time.sleep", self.wait), redirect_stdout(out):
            rc = lead_run.main(args, home=str(Path(tmp, "home")))
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn(("review-standards", "claude"), calls[before:])
        self.assertNotIn(("review-spec", "claude"), calls[before:])
        self.assertLessEqual({kind for role, kind in calls[before:] if role == "builder"}, {"codex"})
        self.assertEqual(record.read_text(), original)
        self.assertNotRegex("".join(self.screen.comments), REPORTED)
        self.assertNotIn("needs-coordinator", self.screen.issue_labels)

    def test_cli_switches_failed_acceptance_with_init_record(self):
        tmp = self.scenario({})
        ws = Path(tmp, "p_ws")
        record = ws / ".herdr-tracks/settings/role_acceptance.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        original = json.dumps(dict(key="role_acceptance", value="claude"))
        record.write_text(original)
        vendors = []
        drive = self.screen.drive

        def dispatch(argv):
            if "tester" in val(argv, "--name"):
                vendors.append(val(argv, "--kind"))
                if len(vendors) == 1:
                    return GONE[0], json.dumps(GONE[1])
            return drive(argv)

        self.screen.drive = dispatch
        rc, result = self.cli(tmp)
        self.assertEqual(vendors, ["claude"], result)
        self.assertEqual(result.get("reason"), "start_failed", result)
        cfg = Path(tmp, "c.toml")
        cfg.write_text(cfg.read_text().replace("[roles]", '[roles]\nacceptance="agy"'))
        args = ["--config", str(cfg), "--issue", "7", "--slug", "demo", "--ws", str(ws),
                "--cwd", tmp, "--box", str(Path(tmp, "box")), "--no-behavior"]
        out = io.StringIO()
        with mock.patch("subprocess.run", self.screen.run), mock.patch("time.sleep", self.wait), redirect_stdout(out):
            rc = lead_run.main(args, home=str(Path(tmp, "home")))
        self.assertEqual(rc, 0, out.getvalue())
        self.assertEqual(vendors, ["claude", "agy"])
        self.assertEqual(record.read_text(), original)
        self.assertNotRegex("".join(self.screen.comments), REPORTED)

    def test_login_report_includes_attempts_and_reason(self):
        self.screen = LoginScreens([])
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(rc, 2, result)
        self.assertEqual(self.screen.labels, ["ready-for-human"])
        body = next((b for b in self.screen.comments if "\n選項\n" in b), "")
        self.assertIn("登入", body)
        self.assertRegex(body, rf"(?<!\d){self.screen.events.count('login')}\s*次")

    def test_lead_guide_names_the_setting_for_every_switchable_role(self):
        rule = next(x for x in read("lead.md").splitlines() if x.startswith("- **角色啟動失敗"))
        for key in ("test_writers", "coding", "acceptance", "code_review", "final_review", "research"):
            with self.subTest(key=key):
                self.assertIn(f"`{key}`", rule)

    def test_lead_guide_matches_start_failure_handling(self):
        self.screen = StartFailedScreens({})
        rc, result = self.cli(_paths.tmpdir())
        guide = read("lead.md")
        with self.subTest("escalation table"):
            row = next(x for x in guide.splitlines() if x.startswith("|") and x.endswith("| `coordinator_decision` |"))
            self.assertNotRegex(row, "驅動 agent 失敗|換輪重啟失敗")
        with self.subTest("round restart"):
            check = next(x for x in guide.splitlines() if x.startswith("- **重啟檢查"))
            self.assertNotRegex(check, "以 `coordinator_decision` 上報|issue 加 `needs-coordinator`")
        with self.subTest("lead action"):
            self.assertRegex(guide, r"(?m)^(?=.*啟動失敗)(?=.*(?:重跑|重試|重新啟動))(?=.*(?:另一家|其他家|換家)).*$")
        with self.subTest("exit code"):
            self.assertRegex(exit_rows(guide)[str(rc)], "啟動失敗")
        with self.subTest("command"):
            self.assertNotEqual(rc, 0)
            self.assertEqual(self.screen.issue_labels, set())
            self.assertNotRegex("".join(self.screen.comments), REPORTED)
            self.assertIn(GONE[1]["error"], json.dumps(result, ensure_ascii=False))
