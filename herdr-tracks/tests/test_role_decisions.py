import unittest

import _paths  # noqa: F401
import handoff


class RoleDecisions(unittest.TestCase):
    def test_worker_decisions_require_redirection(self):
        for role, phase in (("builder", "build"), ("tester", "test"), ("reviewer", "review"),
                            ("researcher", "research"), ("supervisor", "report"), ("admin", "report")):
            with self.subTest(role=role):
                block = handoff.parse(handoff.skeleton(phase, role, 7, None, "", "task"))
                self.assertEqual([], handoff.check_comment(handoff.render("測試說明", block)))
                block["decisions"] = ["測試說明"]
                body = handoff.render("交接", block)
                self.assertEqual([], handoff.check_raw(handoff.blocks(body)[0]))
                self.assertEqual(block, handoff.latest([body]))
                errors = handoff.check_comment(body)
                if role in ("supervisor", "admin"):
                    self.assertEqual([], errors)
                else:
                    message = " ".join(errors)
                    self.assertIn("decisions", message)
                    self.assertIn("[]", message)
                    self.assertRegex(message, "摘要|內文")
                    self.assertIn("blockers", message)

    def test_task_routes_explanations_and_blockers(self):
        import test_lead_run as fixture
        import test_team_fills_sections as sections

        runner, _, _ = fixture.make(_paths.tmpdir())
        runner.ctx.update(round=1, pr=12, head="a" * 40)
        _, drive, _ = sections.verify(fixture.GOOD_ISSUE + sections.EXAMPLE, sections.ROOT)
        research = next(tasks[0] for name, tasks in drive.tasks.items() if "research" in name)
        for role, task in (("researcher", research), ("builder", runner.build_task()),
                           ("reviewer", runner.review_task("spec", 12)), ("tester", runner.review_task("tester", 12))):
            with self.subTest(role=role):
                guidance = "\n".join(line for line in task.splitlines() if "decisions" in line and not line.strip().startswith('"'))
                self.assertFalse("並列入交接留言的 decisions" in guidance)
                self.assertRegex(guidance, r"decisions[^\n]{0,40}\[\]")
                self.assertRegex(guidance, r"說明[^。\n]*(?:摘要|內文)|(?:摘要|內文)[^。\n]*說明")
                self.assertRegex(guidance, r"決[定策][^。\n]*blockers|blockers[^。\n]*決[定策]")

    def test_writer_final_and_redo_tasks_route_explanations(self):
        import test_lead_run as fixture

        runner, _, _ = fixture.make(_paths.tmpdir())
        runner.ctx.update(round=2, pr=12, head="a" * 40)
        tasks = {"first_writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
                 "second_writer": runner.writer_task({"order": 2, "gh_user": "tw"}, "w1"),
                 "final": runner.final_task(2, [], {}),
                 "redo_tester": runner.redo_handoff_task("tester", 2, ["缺欄位"]),
                 "redo_final": runner.redo_handoff_task("final", 2, ["缺欄位"])}
        for role, task in tasks.items():
            with self.subTest(role=role):
                guidance = "\n".join(line for line in task.splitlines() if "decisions" in line and not line.strip().startswith('"'))
                self.assertFalse("並列入交接留言的 decisions" in guidance)
                self.assertRegex(guidance, r"decisions[^\n]{0,40}\[\]")
                self.assertRegex(guidance, r"說明[^。\n]*(?:摘要|內文)|(?:摘要|內文)[^。\n]*說明")
                self.assertRegex(guidance, r"決[定策][^。\n]*blockers|blockers[^。\n]*決[定策]")

    def test_each_chain_role_corrects_before_next_role(self):
        import hashlib
        import json
        from pathlib import Path

        import test_lead_run as fixture
        import test_red_by_tester_chain as chain

        box = Path(_paths.tmpdir())
        drive, order, delivered = chain.chain_drive(), [], []

        class Inbox(fixture.FakeIO):
            def worker_record(self, issue, pr, body, head, **kwargs):
                delivered.append(handoff.parse(body))

        def worker(argv):
            reply = drive(argv)
            name = chain.val(argv, "--name")
            task = drive.tasks[name][-1]
            schema = json.loads(Path(chain.val(argv, "--schema-file")).read_text())
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            record = handoff.parse(task)
            record["decisions"] = [] if name in order else ["測試說明"]
            order.append(name)
            body = handoff.render("結論：測試說明 https://example.org/issues/7", record)
            (box / f"{name}.{digest}.comment.md").write_text(body)
            (box / f"{name}.{digest}.result.json").write_text(json.dumps(json.loads(reply[1])["result"]))
            return reply

        runner, _, _ = fixture.make(str(box), box=str(box), io=Inbox(), drive=worker, resolved=chain.CHAIN)
        result = runner.verify(7)
        self.assertEqual("pass", result["review"])
        self.assertEqual({"builder", "tester", "reviewer"}, {block["role"] for block in delivered})
        self.assertEqual([[]] * len(delivered), [block["decisions"] for block in delivered])
        self.assertEqual(len(set(order)), len(delivered))
        for name in set(order):
            with self.subTest(name=name):
                self.assertEqual(2, order.count(name))
        self.assertEqual(["i7-codex-test-writer"] * 2 + ["i7-claude-test-writer-r2"] * 2 + ["i7-codex-builder"] * 2,
                         order[:6])

    def test_same_tester_corrects_before_delivery(self):
        import hashlib
        import json
        from pathlib import Path

        import test_lead_run as fixture

        box = Path(_paths.tmpdir())
        calls, delivered = [], []

        class Inbox(fixture.FakeIO):
            def worker_record(self, issue, pr, body, head, **kwargs):
                delivered.append(handoff.parse(body))

        def worker(argv):
            name = argv[argv.index("--name") + 1]
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            schema = json.loads(Path(argv[argv.index("--schema-file") + 1]).read_text())
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            record = handoff.parse(task)
            calls.append((name, task))
            if len(calls) == 1:
                record["decisions"] = ["測試說明"]
            else:
                self.assertEqual(2, len(calls))
                record["decisions"] = []
            body = handoff.render("結論：tester-r1 測試說明 https://example.org/issues/7", record)
            (box / f"{name}.{digest}.comment.md").write_text(body)
            result = fixture.finding("tester")
            (box / f"{name}.{digest}.result.json").write_text(json.dumps(result))
            return 0, json.dumps(fixture.ok(result)[1])

        runner, _, _ = fixture.make(str(box), box=str(box), io=Inbox(), drive=worker)
        head = "a" * 40
        runner.ctx.update(pr=12, head=head, round=1, gate_redo=[
            dict(axis="tester", round=1, head=head, errors=["缺欄位"])])
        runner.fix(7, "補交接")
        self.assertEqual(2, len(calls))
        self.assertEqual(calls[0][0], calls[1][0])
        feedback = "\n".join(line for line in calls[1][1].splitlines() if line not in calls[0][1].splitlines())
        self.assertIn("decisions", feedback)
        self.assertEqual([[]], [block["decisions"] for block in delivered])
        self.assertEqual(1, runner.ctx["round"])
        self.assertFalse(runner.io.calls.count(("comment", 7)))

    def retry_tester(self, *, posted=False, polling=False, axis="tester"):
        import hashlib
        import json
        from pathlib import Path

        import test_lead_run as fixture

        box = Path(_paths.tmpdir())
        calls, delivered, published, reviews = [], [], [], []
        action, author, records = ("pr", "tst", published) if axis == "tester" else ("review", "rev", reviews)

        def forge(argv, env=None, **kwargs):
            if argv[:3] == ["gh", "auth", "token"]:
                return 0, "token"
            if argv[:3] == ["gh", "api", "user"]:
                return 0, "lead-acct"
            if argv[:2] == ["gh", "api"] and any("pulls/12/reviews" in arg for arg in argv):
                return 0, "\n".join(reviews) if "--jq" in argv else json.dumps([dict(body=b) for b in reviews])
            self.fail(argv)

        class Inbox(fixture.lead_io.LeadIO):
            def pr_snapshot(self, pr):
                return dict(fixture.SNAP, comments=[dict(body=b, author="tst") for b in published])

            def issue_comments(self, issue, fresh=False):
                return published if issue == 12 else []

            def worker_record(self, issue, pr, body, head, **kwargs):
                delivered.append(handoff.parse(body))

        def worker(argv):
            name = argv[argv.index("--name") + 1]
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            schema = json.loads(Path(argv[argv.index("--schema-file") + 1]).read_text())
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            source = f"{name}.{digest}.comment.md"
            calls.append((name, task))
            self.assertLessEqual(len(calls), 7)
            if polling and len(calls) % 2 == 0:
                return 5, json.dumps({"status": "running", "agent_status": "working"})
            record = handoff.parse(task)
            record["decisions"] = ["測試說明"] if polling or len(calls) == 1 else []
            title = f"結論：{axis}-r1 測試說明 https://example.org/issues/7"
            body = handoff.render(title, record)
            if posted and len(calls) == 1:
                key = hashlib.sha256(json.dumps([7, 12, action, author, source]).encode()).hexdigest()
                records.append(body.replace(title, f"{title}\n\n<!-- outbox:{key} -->"))
            (box / source).write_text(body)
            result = fixture.finding(axis)
            (box / f"{name}.{digest}.result.json").write_text(json.dumps(result))
            return 0, json.dumps(dict(fixture.ok(result)[1], cached=not polling and len(calls) == 1))

        io = Inbox("o/r", "lead-acct", box=str(box), run=self.fail if axis == "tester" else forge)
        runner, _, _ = fixture.make(str(box), box=str(box), io=io, drive=worker)

        def resume():
            runner.ctx.update(pr=12, head="a" * 40, round=1, gate_redo=[
                dict(axis=axis, round=1, head="a" * 40, errors=["缺欄位"])])
            runner.fix(7, "補交接")

        return runner, resume, calls, delivered

    def test_cached_tester_corrects_only_unpublished_handoff(self):
        for posted in (True, False):
            with self.subTest(posted=posted):
                runner, resume, calls, delivered = self.retry_tester(posted=posted)
                resume()
                self.assertIsNone(runner.ctx["blocker"])
                self.assertEqual(1 if posted else 2, len(calls))
                if not posted:
                    self.assertEqual(calls[0][0], calls[1][0])
                    self.assertIn("decisions", calls[1][1][len(calls[0][1]):])
                    self.assertEqual([[]], [block["decisions"] for block in delivered])

    def test_cached_reviewer_corrects_only_unpublished_review(self):
        for posted in (True, False):
            with self.subTest(posted=posted):
                runner, resume, calls, delivered = self.retry_tester(posted=posted, axis="spec")
                resume()
                self.assertIsNone(runner.ctx["blocker"])
                self.assertEqual(1 if posted else 2, len(calls))
                if not posted:
                    self.assertEqual(calls[0][0], calls[1][0])
                    self.assertIn("decisions", calls[1][1][len(calls[0][1]):])
                    self.assertEqual([("reviewer", [])], [(block["role"], block["decisions"]) for block in delivered])

    def test_three_failed_corrections_stop_across_polls(self):
        import lead_run

        runner, resume, calls, delivered = self.retry_tester(polling=True)
        for attempt in range(1, 4):
            with self.assertRaises(lead_run.DriverRunning):
                resume()
            self.assertEqual(2 * attempt, len(calls))
            self.assertIsNone(runner.ctx["blocker"])
        resume()
        self.assertTrue(runner.ctx["blocker"])
        self.assertEqual([], delivered)
        self.assertEqual(7, len(calls))
        self.assertEqual(1, len({name for name, task in calls}))
        self.assertEqual(4, len({task for name, task in calls}))
        self.assertEqual(calls[1::2], calls[2::2])
