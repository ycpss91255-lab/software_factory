from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import test_gate_fail_count as gates
from test_lead import FakeIO
from test_round_restart_runner import LayoutDrive, finding, ok
import test_shared_review_data as shared
import policy


class CommandIO(FakeIO):
    verify = shared.lead_run.lead_io.LeadIO.verify

    def first_dispatch_error(self, ws, issue):
        return None

    def merge(self, issue, binding=None):
        return dict(pr=12, head_sha=shared.G)

    def fix(self, issue, feedback):
        raise shared.lead_run.Waiting("blocked", "退回修正 " + feedback)


class RecordedDrive(LayoutDrive):
    def __call__(self, argv):
        response = super().__call__(argv)
        self.record(argv[argv.index("--name") + 1])
        return response

    def record(self, name):
        schema = json.loads(Path(self.box, f"{name}.schema.json").read_text())
        content = self.tasks[name][-1] + json.dumps(schema, sort_keys=True)
        digest = hashlib.sha256(content.encode()).hexdigest()[:16]
        Path(self.box, f"{name}.state.json").write_text(json.dumps(dict(hash=digest, phase="done", fixes=0)))


class PacketUpgradeTest(unittest.TestCase):
    def setUp(self):
        review = self.configure()
        review.status = "pending"
        self.cli("等待完整測試")
        self.assertEqual(self.round_data()["stages"]["code_review"], "pass")
        self.save_legacy_packet()
        self.assertNotIn("--config", self.replay()["command"])
        review.status = "success"
        review.events.clear()

    def configure(self):
        self.review = review = shared.SharedReviewTest()
        review.setUp()
        review.s.drive.__class__ = RecordedDrive
        self.state = Path(review.s.box, "lead-7.state.json")
        self.config = Path(review.s.box, "sf.toml")
        accounts = "".join(f'{key} = "{value}"\n' for key, value in shared.TWO["accounts"].items())
        self.config.write_text('[roles]\ncoding = "codex"\nreview = "codex"\nacceptance = "claude"\nfinal_review = "claude"\n'
                               '[forge]\nrepo = "o/r"\n[forge.accounts]\n' + accounts)
        self.review.s.io.pr_state = lambda issue: dict(number=12, state="OPEN", headRefOid=shared.G)
        return review

    def save_legacy_packet(self):
        self.packet = self.review.packet()
        replay = self.replay()
        index = replay["command"].index("--config")
        del replay["command"][index:index + 2]
        self.update_packet(command=replay["command"])
        drive = self.review.s.drive
        for name, sent in drive.tasks.items():
            if "review-" in name or "tester" in name:
                for i, task in enumerate(sent):
                    sent[i] = self.legacy_task(task)
                    if (name, task) in drive.saved:
                        drive.saved.remove((name, task))
                        drive.saved.add((name, sent[i]))
                drive.record(name)

    def legacy_task(self, task):
        body, marker, footer = task.partition("\n\n【交接 JSON 區塊")
        old_hash = hashlib.sha256(body.encode()).hexdigest()[:16]
        self.assertIn(f"--head {shared.G} --config {self.config}", body)
        body = body.replace(f"--head {shared.G} --config {self.config}", f"--head {shared.G}")
        new_hash = hashlib.sha256(body.encode()).hexdigest()[:16]
        return body + marker + footer.replace(old_hash, new_hash)

    def cli(self, stop=None, drive=None):
        lead = shared.lead_run
        s = self.review.s
        io = CommandIO([])
        output = StringIO()
        config = Path(s.r.config or self.config)
        if config != self.config:
            config.write_text(config.read_text() + self.config.read_text())
        args = ["--config", str(config), "--issue", "7", "--slug", "demo",
                "--ws", s.r.ws, "--cwd", s.tmp, "--box", s.box, "--base", "agent"]
        io.issue_comments = s.io.issue_comments
        io.issue_body = s.io.issue_body
        io.pr_state = s.io.pr_state
        io.pr_binding = s.io.pr_binding
        io.gh = s.io.gh
        io.gh_user = "lead-acct"
        handoff = {k: v for k, v in gates.TESTER.items() if k != "id"}
        handoff.update(phase="review", role="reviewer", head_sha=shared.G, task_hash="final-r1")
        s.io.snap["comments"] = [gates.cmt(handoff, author="fin-acct", prose="## final-r1 最後把關")]
        with (
            patch.object(lead.use_check, "gate", return_value=(0, {"warnings": []})),
            patch.object(lead.sandbox, "gate", return_value=(0, {})),
            patch.object(lead.trust, "state", return_value="trusted"),
            patch.object(lead.lead_io, "LeadIO", return_value=io),
            patch.object(lead, "_default_drive", drive or s.drive),
            patch.object(lead, "_default_sh", s.r.sh),
            patch.object(lead, "fetch_snapshot", lambda client, repo, pr, wt: s.io.pr_snapshot(pr)),
            patch.object(lead.team_layout, "subprocess_run", s.fh),
            patch.object(lead.time, "sleep", side_effect=lead.Waiting("blocked", "等待完整測試")
                         if self.review.status == "pending" else AssertionError("非預期等待")),
            redirect_stdout(output),
        ):
            rc = lead.main(args)
        result = json.loads(output.getvalue().splitlines()[0])
        self.assertEqual((rc, result["status"]), (2, "blocked") if stop else (0, "done"),
                         (result, io.comments))
        if stop:
            self.assertIn(stop, io.comments[-1])
        return result

    def round_data(self):
        return json.loads(self.state.read_text())["rounds"]["1"]

    def replay(self):
        checks = json.loads(self.packet.read_text())["checks"]
        replay, = [check for check in checks if check["kind"] == "replay"]
        return replay

    def test_upgrade_refreshes_replay_and_keeps_completed_reviews(self):
        result = self.cli()
        verdict = self.round_data().get("verdict", {})
        self.assertEqual(verdict.get("review"), "pass", result)
        self.assertEqual(self.review.events.count("replay"), 1)
        self.assertFalse(any("review-spec" in e or "review-standards" in e
                             for e in self.review.events), self.review.events)
        self.assertEqual(sum("review-final" in e for e in self.review.events), 1)
        replay = self.replay()
        cmd = replay["command"]
        self.assertEqual(cmd[cmd.index("--config") + 1], str(self.config))
        self.assertEqual(cmd[cmd.index("--head") + 1], shared.G)
        self.assertEqual(replay["exit_code"], 0)

    def test_upgrade_sends_no_new_task_to_completed_reviewers(self):
        tasks = self.review.s.drive.tasks
        completed = {name: list(sent) for name, sent in tasks.items()
                     if any(role in name for role in ("review-spec", "review-standards", "tester"))}
        self.assertEqual(len(completed), 3, completed.keys())
        result = self.cli()
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        for name, sent in completed.items():
            self.assertEqual(set(tasks[name]), set(sent), f"{name} 收到不同的任務，會重新審查")

    def test_upgrade_during_first_stage_keeps_finished_reviewers(self):
        review = self.configure()
        drive = review.s.drive

        def hold(argv):
            if "review-standards" in argv[argv.index("--name") + 1]:
                raise shared.lead_run.Waiting("blocked", "等待規範審查")
            return drive(argv)

        self.cli("等待規範審查", drive=hold)
        self.save_legacy_packet()
        self.assertNotIn("--config", self.replay()["command"])
        self.assertNotIn("code_review", self.round_data()["stages"])
        finished = {name: set(sent) for name, sent in drive.tasks.items()
                    if "review-" in name or "tester" in name}
        self.assertCountEqual(finished, ["i7-codex-review-spec", "i7-claude-tester"])
        review.events.clear()
        result = self.cli()
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        self.assertEqual(review.events.count("replay"), 1)
        self.assertIn("i7-codex-review-standards", drive.tasks)
        for name, sent in finished.items():
            self.assertEqual(set(drive.tasks[name]), sent, f"{name} 收到不同的任務，會重新審查")

    def assert_first_replay_allowed(self, name):
        s = self.review.s
        self.assertNotIn(name, s.drive.tasks)
        self.assertNotIn("--config", self.replay()["command"])
        self.cli()
        task = s.drive.tasks[name][0]
        command, = re.findall(r"python3 -I \S*accept\.py --replay[^\n]*", task)
        ctx = {"worktree": s.r.wt_path, "box": s.box, "ws": s.r.ws}
        pol = policy.load()
        refreshed = " ".join(self.replay()["command"])
        self.assertEqual(policy.decide_command(pol, "reviewer", refreshed, ctx, s.tmp), ("allow", ""))
        decision = policy.decide_command(pol, "reviewer", command, ctx, s.tmp)
        self.assertEqual(decision, ("allow", ""))

    def test_first_standards_replay_allowed_after_upgrade(self):
        review = self.configure()

        def hold(argv):
            if "review-standards" in argv[argv.index("--name") + 1]:
                raise shared.lead_run.Waiting("blocked", "等待規範審查")
            return review.s.drive(argv)

        self.cli("等待規範審查", drive=hold)
        self.save_legacy_packet()
        self.assert_first_replay_allowed("i7-codex-review-standards")

    def test_first_final_replay_allowed_after_upgrade(self):
        self.configure()
        self.hold_final(legacy=True)
        self.assertEqual(self.round_data()["stages"]["full_suite"], "success")
        self.assert_first_replay_allowed("i7-claude-review-final")

    def interrupt_after(self, *roles):
        drive = self.review.s.drive

        def interrupt(argv):
            response = drive(argv)
            if any(role in argv[argv.index("--name") + 1] for role in roles):
                raise shared.lead_run.Waiting("blocked", "角色完成後中斷")
            return response

        self.cli("角色完成後中斷", drive=interrupt)

    def test_upgrade_keeps_reviewers_finished_before_result_was_recorded(self):
        review = self.configure()
        self.interrupt_after("review-spec", "review-standards", "tester")
        self.save_legacy_packet()
        self.assertNotIn("--config", self.replay()["command"])
        self.assertNotIn("code_review", self.round_data()["stages"])
        tasks = review.s.drive.tasks
        finished = {name: set(sent) for name, sent in tasks.items()
                    if "review-" in name or "tester" in name}
        self.assertCountEqual(finished, ["i7-codex-review-spec", "i7-codex-review-standards", "i7-claude-tester"])
        result = self.cli()
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        renewed = [name for name, sent in finished.items() if set(tasks[name]) != sent]
        self.assertEqual(renewed, [], "已完成的審查者收到不同的任務，會重新審查")

    def test_second_upgrade_in_same_round_keeps_final_review_task(self):
        self.interrupt_after("review-final")
        tasks = self.review.s.drive.tasks
        finished = set(tasks["i7-claude-review-final"])
        self.assertEqual(len(finished), 1)
        calls = self.review.related_files(["tests/test_a.py"])
        self.review.s.r.config = None
        self.config.write_text(self.config.read_text() + '[test]\ncommand = ["remote-test", "--single"]\n')
        result = self.cli()
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        self.assertEqual(calls, [["remote-test", "--single", "tests/test_a.py"]])
        self.assertTrue(set(tasks["i7-claude-review-final"]) == finished,
                        "最後把關收到不同的任務，會重新審查")

    def assert_reviewed_again(self):
        tasks = self.review.s.drive.tasks
        before = {name: set(sent) for name, sent in tasks.items()}
        self.cli()
        for role in ("review-spec", "review-standards", "tester"):
            renewed = [name for name, sent in tasks.items()
                       if role in name and set(sent) - before.get(name, set())]
            self.assertTrue(renewed, f"{role} 沒有重新審查變動後的內容")

    def test_upgrade_spec_packet_contains_changed_issue(self):
        s = self.review.s
        s.io.body += "\n新增一項需求。\n"
        issues = []

        def capture(argv):
            if "review-spec" in argv[argv.index("--name") + 1]:
                task = Path(argv[argv.index("--task-file") + 1]).read_text()
                packet, = [p for p in Path(s.box).glob(f"*-{shared.G}.json") if str(p) in task]
                issues.append(json.loads(packet.read_text())["issue"])
            return s.drive(argv)

        self.cli(drive=capture)
        self.assertTrue(issues)
        for issue in issues:
            self.assertIn("新增一項需求。", issue)

    def test_upgrade_spec_packet_contains_changed_pr_body(self):
        s = self.review.s
        s.io.snap["body"] += "\n補充一段說明。\n"
        bodies = []

        def capture(argv):
            if "review-spec" in argv[argv.index("--name") + 1]:
                task = Path(argv[argv.index("--task-file") + 1]).read_text()
                packet, = [p for p in Path(s.box).glob(f"*-{shared.G}.json") if str(p) in task]
                bodies.append(json.loads(packet.read_text())["body"])
            return s.drive(argv)

        self.cli(drive=capture)
        self.assertTrue(bodies)
        for body in bodies:
            self.assertIn("補充一段說明。", body)

    def test_upgrade_reviewer_tasks_contain_changed_issue(self):
        s = self.review.s
        before = {name: set(sent) for name, sent in s.drive.tasks.items()}
        s.io.body += "\n新增一項需求。\n"
        self.cli()
        for role in ("review-spec", "review-standards", "tester", "review-final"):
            renewed = [task for name, sent in s.drive.tasks.items() if role in name
                       for task in sent if task not in before.get(name, set())]
            self.assertTrue(renewed, f"{role} 沒有收到新任務")
            for task in renewed:
                self.assertTrue("新增一項需求。" in task, f"{role} 的任務附錄仍是舊內文")

    def test_upgrade_records_new_minor_and_finishes(self):
        s = self.review.s
        s.io.body += "\n新增一項需求。\n"
        minor = dict(file="a.py", issue="新需求的用詞不一致", fix="統一用詞",
                     severity="minor", needs_decision="none")
        s.drive.on("review-spec", ok(finding("spec", [minor])))
        self.cli()
        rounds = json.loads(self.state.read_text())["rounds"]
        latest = rounds[max(rounds, key=int)]
        self.assertEqual(latest["verdict"]["review"], "pass")
        spec, = [r for r in latest["stages"]["review_results"] if r["axis"] == "spec"]
        self.assertIn(minor, spec["findings"])

    def test_upgrade_with_changed_issue_reviews_again(self):
        self.review.s.io.body += "\n新增一項需求。\n"
        self.assert_reviewed_again()

    def test_upgrade_with_changed_pr_body_reviews_again(self):
        self.review.s.io.snap["body"] += "\n補充一段說明。\n"
        self.assert_reviewed_again()

    def test_upgrade_with_changed_pr_diff_reviews_again(self):
        shell = self.review.s.r.sh

        def changed(argv, **kwargs):
            code, output = shell(argv, **kwargs)
            if "diff" in argv and "--name-only" not in argv:
                output += "+another_value\n"
            return code, output

        self.review.s.r.sh = changed
        self.assert_reviewed_again()

    def test_upgrade_with_changed_decision_reviews_again(self):
        records = [dict(author="adm", body="決定：保留雙向查詢 [decision:owner-0123456789]")]
        with patch.object(CommandIO, "issue_comment_records", create=True, new=lambda io, issue: records):
            self.assert_reviewed_again()

    def hold_final(self, legacy=False):
        drive = self.review.s.drive

        def hold(argv):
            if "review-final" in argv[argv.index("--name") + 1]:
                raise shared.lead_run.Waiting("blocked", "等待最後把關")
            return drive(argv)

        self.cli("等待最後把關", drive=hold)
        if legacy:
            self.save_legacy_packet()

    def test_upgrade_at_final_stage_survives_another_restart(self):
        self.configure()
        self.hold_final(legacy=True)
        self.assertEqual(self.round_data()["stages"]["full_suite"], "success")
        self.assertNotIn("--config", self.replay()["command"])
        self.review.events.clear()
        self.hold_final()
        outcome = self.cli()
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", outcome)
        self.assertEqual(self.review.events.count("replay"), 1)
        started = [e for e in self.review.events if "review-" in e or "tester" in e]
        self.assertEqual(started, ["i7-claude-review-final"])

    def test_upgrade_after_final_review_finished_keeps_its_task(self):
        self.configure()
        drive = self.review.s.drive

        def interrupt(argv):
            response = drive(argv)
            if "review-final" in argv[argv.index("--name") + 1]:
                raise shared.lead_run.Waiting("blocked", "最後把關完成後中斷")
            return response

        self.cli("最後把關完成後中斷", drive=interrupt)
        self.save_legacy_packet()
        self.assertNotIn("--config", self.replay()["command"])
        finished = set(drive.tasks["i7-claude-review-final"])
        self.assertEqual(len(finished), 1)
        self.review.events.clear()
        result = self.cli()
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        self.assertEqual(self.review.events.count("replay"), 1)
        self.assertEqual(set(drive.tasks["i7-claude-review-final"]), finished,
                         "最後把關收到不同的任務，會重新審查")

    def test_upgrade_during_first_stage_keeps_later_final_review_task(self):
        review = self.configure()
        drive = review.s.drive

        def hold(argv):
            if "review-standards" in argv[argv.index("--name") + 1]:
                raise shared.lead_run.Waiting("blocked", "等待規範審查")
            return drive(argv)

        def interrupt(argv):
            response = drive(argv)
            if "review-final" in argv[argv.index("--name") + 1]:
                raise shared.lead_run.Waiting("blocked", "最後把關完成後中斷")
            return response

        self.cli("等待規範審查", drive=hold)
        self.assertNotIn("code_review", self.round_data()["stages"])
        self.save_legacy_packet()
        self.assertNotIn("--config", self.replay()["command"])
        self.cli("最後把關完成後中斷", drive=interrupt)
        self.assertEqual(self.round_data()["stages"]["code_review"], "pass")
        finished = set(drive.tasks["i7-claude-review-final"])
        self.assertEqual(len(finished), 1)
        result = self.cli()
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        self.assertEqual(set(drive.tasks["i7-claude-review-final"]), finished,
                         "最後把關收到不同的任務，會重新審查")

    def test_upgrade_reruns_changed_related_command(self):
        calls = self.review.related_files(["tests/test_a.py"])
        result = self.cli()
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        command = ["remote-test", "--single", "tests/test_a.py"]
        self.assertEqual(calls, [command])
        checks = json.loads(self.packet.read_text())["checks"]
        related, = [check for check in checks if check["kind"] == "related"]
        self.assertEqual((related["command"], related["exit_code"], related["output"]),
                         (command, 0, "remote OK tests=1"))

    def test_upgrade_returns_failed_replay_for_correction(self):
        self.review.failed = "replay"
        result = self.cli("退回修正")
        verdict = self.round_data().get("verdict", {})
        self.assertEqual(verdict.get("review"), "return", result)
        self.assertIn("unique_check_error", verdict["feedback"])
        self.assertEqual(self.review.events.count("replay"), 1)
        self.assertFalse(any("review-" in e for e in self.review.events))
        self.assertEqual(self.replay()["exit_code"], 1)

    def assert_stopped(self, reason):
        self.cli(reason)
        self.assertNotIn("verdict", self.round_data())
        self.assertEqual(self.review.events, [])

    def test_truncated_packet_still_stops(self):
        self.packet.write_bytes(self.packet.read_bytes()[:12])
        self.assert_stopped("審查資料不完整")

    def update_packet(self, head=shared.G, **changes):
        packet = json.loads(self.packet.read_text())
        packet["head"] = head
        replay, = [c for c in packet["checks"] if c["kind"] == "replay"]
        replay.update(changes)
        self.packet.write_text(json.dumps(packet))
        state = json.loads(self.state.read_text())
        stages = state["rounds"]["1"]["stages"]
        key = "suite_digest" if "suite_digest" in stages else "review_digest"
        stages[key] = hashlib.sha256(self.packet.read_bytes()).hexdigest()
        self.state.write_text(json.dumps(state))

    def assert_invalid_packet(self, head=shared.G, **changes):
        self.update_packet(head, **changes)
        self.assert_stopped("head 或檢查清單不符" if head != shared.G else "指令或結果不符")

    def test_other_packet_head_still_stops(self):
        self.assert_invalid_packet(head="d" * 40)

    def test_other_check_kind_still_stops(self):
        self.assert_invalid_packet(kind="related")

    def test_invalid_exit_code_still_stops(self):
        self.assert_invalid_packet(exit_code="0")

    def test_invalid_output_still_stops(self):
        self.assert_invalid_packet(output=None)
