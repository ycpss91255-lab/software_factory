import hashlib
import json
import unittest
from pathlib import Path

import _paths
import handoff
import lead
import lead_run
from test_handoff_precheck import BROKEN, PROSE
from test_lead_local_decisions import CleanupIO
from test_lead_run import make
from test_red_by_tester_chain import CHAIN, chain_drive, val


def reply_file(argv, task, reply, body):
    schema = json.loads(Path(val(argv, "--schema-file")).read_text())
    digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
    stem = Path(val(argv, "--box")) / (val(argv, "--name") + "." + digest)
    Path(f"{stem}.comment.md").write_text(body)
    Path(f"{stem}.result.json").write_text(json.dumps(json.loads(reply[1])["result"]))


class Inbox(CleanupIO):
    unknown = 0

    def __init__(self):
        super().__init__()
        self.sent = []

    def worker_record(self, issue, pr, body, head, **kwargs):
        self.sent.append(body)


class LeadPrecheck(unittest.TestCase):
    def run_flow(self, io, dispatch):
        runner, _, _ = make(_paths.tmpdir(), drive=dispatch, io=io, resolved=CHAIN,
                            patch_id_fn=lambda: io.head)
        runner.bind(io)
        return lead_run.exit_code(lead.run_issue(7, io, max_failures=3)["status"])

    def test_only_corrected_review_reaches_publication(self):
        for bad in ("tool", PROSE, BROKEN):
            with self.subTest(bad=bad):
                io, drive = Inbox(), chain_drive()
                valid = []

                def dispatch(argv):
                    reply = drive(argv)
                    name = val(argv, "--name")
                    if "review-spec" in name:
                        task = drive.tasks[name][-1]
                        block = handoff.parse(task)
                        valid.append(handoff.render(PROSE, block))
                        invalid = handoff.render(PROSE, dict(block, next="Codex")) if bad == "tool" else bad
                        reply_file(argv, task, reply, invalid if len(valid) == 1 else valid[-1])
                    return reply

                code = self.run_flow(io, dispatch)
                self.assertEqual(io.sent, [valid[-1]])
                self.assertEqual(code, 0, io.records[-1:])

    def test_repeated_bad_handoff_escalates_without_publishing(self):
        io, drive = Inbox(), chain_drive()

        def dispatch(argv):
            reply = drive(argv)
            name = val(argv, "--name")
            if "review-spec" in name:
                task = drive.tasks[name][-1]
                block = dict(handoff.parse(task), next="Codex")
                reply_file(argv, task, reply, handoff.render(PROSE, block))
            return reply

        code = self.run_flow(io, dispatch)
        self.assertEqual(code, 2, io.records[-1:])
        self.assertEqual(io.sent, [])
        self.assertTrue(any("交接" in body for body in io.issue_comments(7)))

    def test_repeated_missing_or_broken_block_escalates_without_publishing(self):
        for bad in (PROSE, BROKEN):
            with self.subTest(bad=bad):
                io, drive = Inbox(), chain_drive()

                def dispatch(argv):
                    reply = drive(argv)
                    name = val(argv, "--name")
                    if "review-spec" in name:
                        reply_file(argv, drive.tasks[name][-1], reply, bad)
                    return reply

                code = self.run_flow(io, dispatch)
                self.assertEqual(code, 2, io.records[-1:])
                self.assertEqual(io.sent, [])

    def test_every_role_corrects_gate_violations_before_publication(self):
        from test_lead_run import ok
        from test_two_stage_review import FINAL_PASS, TWO

        roles = ("test-writer", "builder", "review-spec", "review-standards", "tester", "review-final")
        resolved = dict(TWO, chain=dict(TWO["chain"], test_writers=TWO["chain"]["test_writers"][:1]))
        for change in (dict(blockers=["Codex https://example.org/issues/7"]), dict(blockers=["缺少權限"]),
                       dict(next="可能是設定錯誤")):
            with self.subTest(change=change):
                io, drive, valid = Inbox(), chain_drive(), {}
                drive.on("review-final", ok(FINAL_PASS))

                def dispatch(argv):
                    reply = drive(argv)
                    name = val(argv, "--name")
                    task = drive.tasks[name][-1]
                    block = handoff.parse(task)
                    role = next(role for role in roles if role in name)
                    prose = f"{PROSE}\n交接角色：{role}"
                    body = handoff.render(prose, block if role in valid else dict(block, **change))
                    valid[role] = handoff.render(prose, block)
                    reply_file(argv, task, reply, body)
                    return reply

                runner, _, _ = make(_paths.tmpdir(), drive=dispatch, io=io, resolved=resolved,
                                    patch_id_fn=lambda: io.head)
                runner.bind(io)
                lead.run_issue(7, io, max_failures=3)
                self.assertCountEqual([body.splitlines()[1] for body in io.sent],
                                      [f"交接角色：{role}" for role in roles])
                self.assertEqual(io.sent, list(valid.values()))


class MergeInbox(Inbox):
    def publish_bad(self):
        from test_review_handoff_gate import GOOD

        block = dict(GOOD, head_sha=self.head, blockers=["Codex https://example.org/issues/7"], task_hash="spec-r1")
        self.snap = dict(self.snap, comments=[dict(author="rev", body=handoff.render("spec-r1", block))])

    def worker_record(self, issue, pr, body, head, **kwargs):
        super().worker_record(issue, pr, body, head, **kwargs)
        if "補交" in body:
            self.snap["comments"].append(dict(author=kwargs["author"], body=body))


class MergePrecheck(unittest.TestCase):
    def test_merge_recheck_requests_one_supplement_without_new_review(self):
        io, drive = MergeInbox(), chain_drive()
        reviews = []

        def dispatch(argv):
            reply = drive(argv)
            name = val(argv, "--name")
            task = drive.tasks[name][-1]
            if "review-spec" in name and "規格審查" not in reviews:
                io.publish_bad()
                reviews.append("規格審查")
            elif "review-" in name or "tester" in name:
                if "review-spec" in name and "不重做審查" in task:
                    body = handoff.render("結論：spec-r1 補交 https://example.org/issues/7", handoff.parse(task))
                else:
                    reviews.append(name)
                    body = handoff.render(f"結論：第 {len(reviews)} 份審查 https://example.org/issues/7", handoff.parse(task))
                reply_file(argv, task, reply, body)
            return reply

        code = LeadPrecheck.run_flow(self, io, dispatch)
        self.assertEqual(code, 0, io.records[-1:])
        self.assertEqual(sum("spec-r1 補交" in body for body in io.sent), 1)
        self.assertEqual(sum("份審查" in body for body in io.sent), 2)
        self.assertFalse(any("合併閘門拒絕" in body for body in io.issue_comments(7)))

    def test_two_returns_then_supplement_preserves_third_review_return(self):
        from test_cap_decision import BUILDER
        from test_lead_run import finding, ok
        from test_stale_verdict import SPEC_FAIL, SPEC_FAIL2

        io, drive = MergeInbox(), chain_drive()
        heads = iter("bcdef")
        passed = ok(finding("spec"))
        third = dict(SPEC_FAIL, checks=[dict(SPEC_FAIL["checks"][0], reason="缺少輸入檢查"),
                                        *SPEC_FAIL["checks"][1:]])
        drive.on("review-spec", ok(SPEC_FAIL), ok(SPEC_FAIL2), passed, ok(third), passed)

        def dispatch(argv):
            reply = drive(argv)
            name = val(argv, "--name")
            task = drive.tasks[name][-1]
            if name == BUILDER:
                io.head = next(heads) * 40
                if io.head == "d" * 40:
                    io.publish_bad()
            if "review-spec" in name and "不重做審查" in task:
                body = handoff.render("結論：spec-r1 補交 https://example.org/issues/7", handoff.parse(task))
                reply_file(argv, task, reply, body)
            return reply

        code = LeadPrecheck.run_flow(self, io, dispatch)
        self.assertEqual(len(io.sent), 1, io.records[-1:])
        self.assertEqual(code, 0, io.records[-1:])
        self.assertFalse([body for body in io.issue_comments(7) if "類別：程式檢查" in body])

    def test_rejected_supplements_stop_after_bounded_attempts(self):
        for error, title in (("Codex https://example.org/issues/7", "結論：spec-r1 補交"), (None, "結論：spec-r1 重送")):
            with self.subTest(error=error):
                io, drive, redone = MergeInbox(), chain_drive(), []

                def dispatch(argv):
                    reply = drive(argv)
                    name = val(argv, "--name")
                    task = drive.tasks[name][-1]
                    if "review-spec" in name and "不重做審查" in task:
                        redone.append(name)
                        self.assertLess(len(redone), 20)
                        block = handoff.parse(task)
                        body = handoff.render(f"{title} https://example.org/issues/7",
                                              dict(block, blockers=[error]) if error else block)
                        reply_file(argv, task, reply, body)
                    elif "review-spec" in name:
                        io.publish_bad()
                    return reply

                code = LeadPrecheck.run_flow(self, io, dispatch)
                self.assertEqual(code, 2, io.records[-1:])
                self.assertIn("補交接留言", io.issue_comments(7)[-1])
                if error:
                    self.assertEqual(io.sent, [])
                else:
                    self.assertEqual(len(io.sent), 1)
                    self.assertIn(title, io.sent[0])

    def test_rerun_after_approve_at_limit_repairs_merge_handoff(self):
        import decisions
        from test_cap_decision import BUILDER
        from test_lead_run import ok
        from test_stale_verdict import SPEC_FAIL, SPEC_FAIL2

        io, tmp, heads, text = MergeInbox(), _paths.tmpdir(), iter("bcdef"), "核准繼續驗收。"

        def process(approved, *reviews):
            drive = chain_drive()
            if reviews:
                drive.on("review-spec", *reviews)

            def dispatch(argv):
                reply = drive(argv)
                name = val(argv, "--name")
                task = drive.tasks[name][-1]
                if name == BUILDER:
                    io.head = next(heads) * 40
                if "review-spec" in name and "不重做審查" in task:
                    body = handoff.render("結論：spec-r1 補交 https://example.org/issues/7", handoff.parse(task))
                    reply_file(argv, task, reply, body)
                elif "review-spec" in name and approved:
                    io.publish_bad()
                return reply

            runner, _, _ = make(tmp, drive=dispatch, io=io, resolved=CHAIN, patch_id_fn=lambda: io.head)
            runner.bind(io)
            return lead_run.exit_code(lead.run_issue(7, io, max_failures=3)["status"])

        code = process(False, ok(SPEC_FAIL), ok(SPEC_FAIL2), ok(SPEC_FAIL), ok(SPEC_FAIL2))
        self.assertEqual(code, 2, io.records[-1:])
        self.assertIn("超過上限", io.records[-1]["body"])
        io.comment(7, decisions.coordinator_comment("approve", "#819", text, "2026-12-30"))
        self.assertIsNone(lead_run.apply_decision(io, 7, text))
        before = len(io.issue_comments(7))
        code = process(True)
        self.assertEqual(len(io.sent), 1, io.records[-1:])
        self.assertEqual(code, 0, io.records[-1:])
        self.assertFalse([body for body in io.issue_comments(7)[before:] if "等待 coordinator" in body])

    def test_approve_at_limit_repairs_handoff_before_review_cap(self):
        import decisions
        from test_cap_decision import BUILDER
        from test_lead_run import finding, ok
        from test_stale_verdict import SPEC_FAIL, SPEC_FAIL2

        io, drive = MergeInbox(), chain_drive()
        heads = iter("bcdef")
        drive.on("review-spec", ok(SPEC_FAIL), ok(SPEC_FAIL2), ok(SPEC_FAIL), ok(finding("spec")))

        def dispatch(argv):
            reply = drive(argv)
            name = val(argv, "--name")
            task = drive.tasks[name][-1]
            if name == BUILDER:
                io.head = next(heads) * 40
                if io.head == "e" * 40:
                    io.comment(7, decisions.coordinator_comment("approve", "#819", "核准繼續驗收。", "2026-12-30"))
                    io.publish_bad()
            if "review-spec" in name and "不重做審查" in task:
                body = handoff.render("結論：spec-r1 補交 https://example.org/issues/7", handoff.parse(task))
                reply_file(argv, task, reply, body)
            return reply

        code = LeadPrecheck.run_flow(self, io, dispatch)
        self.assertEqual(len(io.sent), 1, io.records[-1:])
        self.assertEqual(code, 0, io.records[-1:])
