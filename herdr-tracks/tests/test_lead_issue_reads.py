import contextlib
import io
import json
import tempfile
import unittest

import _paths  # noqa: F401
import handoff
import lead_io


class IssueReads(unittest.TestCase):
    def setUp(self):
        self.views = []
        self.fail_next = False
        self.version = "old"
        self.io = lead_io.LeadIO("org/repo", "lead", run=self.run_gh)

    def run_gh(self, cmd, env=None, stdin=None):
        if cmd[1] in ("auth", "api"):
            return 0, "lead"
        if cmd[1:3] in (["issue", "comment"], ["issue", "edit"]):
            self.version = "new"
            return 0, ""
        self.assertEqual(cmd[:3], ["gh", "issue", "view"])
        fields = cmd[cmd.index("--json") + 1].split(",")
        self.views.append((cmd[3], set(fields)))
        if self.fail_next:
            self.fail_next = False
            return 1, "permission denied"
        body = f"{cmd[3]}-{self.version}"
        data = dict(body=body, labels=[dict(name="bug")],
                    comments=[dict(body="note", author=dict(login="lead"), url="link")])
        if "--jq" in cmd and len(fields) == 1:
            return 0, dict(body=body, labels='["bug"]', comments='["note"]')[fields[0]]
        return 0, json.dumps({key: data[key] for key in fields})

    def test_reuse_issue_fields_after_retry(self):
        self.fail_next = True
        with self.assertRaises(lead_io.GhError):
            self.io.issue_body(793)
        self.assertEqual(self.io.issue_body(793), "793-old")
        self.assertEqual(self.io.labels(793), ["bug"])
        self.assertEqual(self.io.issue_comments(793), ["note"])
        self.assertEqual(self.io.issue_body(794), "794-old")
        self.assertEqual(self.io.issue_comments(793), ["note"])
        self.assertEqual([n for n, _ in self.views], ["793", "793", "794"])
        self.assertTrue({"body", "labels", "comments"} <= self.views[1][1])

    def test_reload_once_after_issue_write(self):
        writes = (self.io.comment, self.io.add_label, self.io.remove_label)
        for issue, write in enumerate(writes, 800):
            with self.subTest(write=write.__name__):
                self.version = "old"
                self.assertEqual(self.io.issue_body(issue), f"{issue}-old")
                before = len(self.views)
                write(issue, "bug")
                self.assertEqual(len(self.views), before)
                self.assertEqual(self.io.issue_body(issue), f"{issue}-new")
                self.assertEqual(len(self.views), before + 1)
                self.assertEqual(self.io.issue_body(issue), f"{issue}-new")
                self.assertEqual(len(self.views), before + 1)


class ForgeReads(unittest.TestCase):
    def setUp(self):
        self.views = []
        self.fault = None
        self.invalid_field = None
        self.issues = {}
        self.seed("793")
        self.seed("794")

    def seed(self, number):
        self.issues[number] = dict(
            body="old-body", labels=["bug"], comments=[dict(author="owner", body="note", url="link-1")])

    def connect(self, box=None):
        return lead_io.LeadIO("org/repo", "lead", run=self.run_gh, box=box)

    def box(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return tmp.name

    def run_gh(self, cmd, env=None, stdin=None):
        if cmd[1] in ("auth", "api"):
            return 0, "lead"
        issue = self.issues[cmd[3]]
        if cmd[1:3] == ["issue", "comment"]:
            issue["comments"].append(dict(author="lead", body=stdin, url="link-new"))
            return 0, "link-new"
        if cmd[1:3] == ["issue", "edit"]:
            for flag, value in zip(cmd, cmd[1:]):
                if flag == "--add-label":
                    issue["labels"].append(value)
                if flag == "--remove-label":
                    issue["labels"].remove(value)
            return 0, ""
        self.assertEqual(cmd[:3], ["gh", "issue", "view"])
        self.views.append(cmd[3])
        if self.fault:
            return 1, self.fault
        fields = cmd[cmd.index("--json") + 1].split(",")
        if "--jq" in cmd and len(fields) == 1:
            if fields == ["body"]:
                return 0, issue["body"]
            if fields == ["comments"] and ".author.login" not in cmd[cmd.index("--jq") + 1]:
                return 0, json.dumps([c["body"] for c in issue["comments"]])
            return 0, json.dumps(issue[fields[0]])
        data = dict(body=issue["body"], labels=[dict(name=n) for n in issue["labels"]],
                    comments=[dict(c, author=dict(login=c["author"])) for c in issue["comments"]])
        if self.invalid_field:
            data[self.invalid_field] = [{}] if self.invalid_field == "labels" else [None]
        return 0, json.dumps({key: data[key] for key in fields})

    def test_invalid_element_requires_new_read(self):
        for field, method in (("labels", "labels"), ("comments", "issue_comments")):
            with self.subTest(field=field):
                self.views.clear()
                client = self.connect()
                self.invalid_field = field
                with self.assertRaises((lead_io.GhError, KeyError, AttributeError)):
                    getattr(client, method)(793)
                self.invalid_field = None
                self.assertEqual(client.issue_body(793), "old-body")
                self.assertEqual(self.views, ["793", "793"])

    def test_invalid_element_preserves_last_offline_copy(self):
        for field, method in (("labels", "labels"), ("comments", "issue_comments")):
            with self.subTest(field=field):
                box = self.box()
                self.seed("793")
                self.fault = self.invalid_field = None
                self.assertEqual(self.connect(box).issue_body(793), "old-body")
                self.issues["793"]["body"] = "invalid-copy"
                self.invalid_field = field
                with self.assertRaises((lead_io.GhError, KeyError, AttributeError)):
                    getattr(self.connect(box), method)(793)
                self.fault = "HTTP 502"
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(self.connect(box).issue_body(793), "old-body")

    def connect_with_bad_author(self, box=None):
        def forge(cmd, env=None, stdin=None):
            rc, out = self.run_gh(cmd, env, stdin)
            if rc or cmd[1:3] != ["issue", "view"]:
                return rc, out
            data = json.loads(out)
            data["comments"][0]["author"] = "owner"
            return 0, json.dumps(data)
        return lead_io.LeadIO("org/repo", "lead", run=forge, box=box)

    def test_invalid_author_requires_new_read(self):
        client = self.connect_with_bad_author()
        with self.assertRaises((lead_io.GhError, AttributeError)):
            client.issue_comment_records(793)
        with contextlib.suppress(lead_io.GhError):
            client.issue_body(793)
        self.assertEqual(self.views, ["793", "793"])

    def test_invalid_author_preserves_last_offline_copy(self):
        box = self.box()
        self.assertEqual(self.connect(box).issue_body(793), "old-body")
        self.issues["793"]["body"] = "invalid-copy"
        with self.assertRaises((lead_io.GhError, AttributeError)):
            self.connect_with_bad_author(box).issue_comment_records(793)
        self.fault = "HTTP 502"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.connect(box).issue_body(793), "old-body")

    def test_comment_records_share_issue_read(self):
        for box in (None, self.box()):
            with self.subTest(box=bool(box)):
                self.views.clear()
                client = self.connect(box)
                self.assertEqual(client.issue_comment_records(793),
                                 [dict(author="owner", body="note", url="link-1")])
                self.assertEqual(client.issue_body(793), "old-body")
                self.assertEqual(client.labels(793), ["bug"])
                self.assertEqual(client.issue_comments(793), ["note"])
                self.assertEqual(client.issue_comment_records(793),
                                 [dict(author="owner", body="note", url="link-1")])
                self.assertEqual(self.views, ["793"])

    def test_status_change_without_box_replaces_other_clients_status(self):
        first, second = self.connect(), self.connect()
        self.assertEqual(first.labels(793), ["bug"])
        second.add_label(793, "needs-decision")
        self.views.clear()
        first.add_label(793, "needs-info")
        self.assertIn("793", self.views)
        self.assertCountEqual(self.connect().labels(793), ["bug", "needs-info"])

    def test_queued_write_reloads_only_that_issue(self):
        writes = (("comment", "done", ["bug"], ["note", "done"]),
                  ("add_label", "docs", ["bug", "docs"], ["note"]),
                  ("remove_label", "bug", [], ["note"]))
        for write, value, labels, comments in writes:
            with self.subTest(write=write):
                self.seed("793")
                client = self.connect(self.box())
                for issue in (793, 794):
                    self.assertEqual(client.labels(issue), ["bug"])
                    self.assertEqual(client.issue_comments(issue), ["note"])
                getattr(client, write)(793, value)
                self.views.clear()
                self.assertEqual(client.labels(793), labels)
                self.assertEqual([c.splitlines()[-1] for c in client.issue_comments(793)], comments)
                self.assertEqual([r["body"].splitlines()[-1] for r in client.issue_comment_records(793)], comments)
                self.assertEqual(client.labels(794), ["bug"])
                self.assertEqual(self.views, ["793"])

    def test_write_with_lost_reply_requires_new_read(self):
        def forge(cmd, env=None, stdin=None):
            rc, out = self.run_gh(cmd, env, stdin)
            if cmd[1:3] in (["issue", "comment"], ["issue", "edit"]):
                return 1, "connection reset by peer"
            return rc, out

        writes = (("comment", "done", ["bug"], ["note", "done"]),
                  ("add_label", "docs", ["bug", "docs"], ["note"]),
                  ("remove_label", "bug", [], ["note"]))
        for write, value, labels, comments in writes:
            with self.subTest(write=write):
                self.seed("793")
                self.views.clear()
                client = lead_io.LeadIO("org/repo", "lead", run=forge)
                self.assertEqual(client.labels(793), ["bug"])
                with self.assertRaises(lead_io.GhError):
                    getattr(client, write)(793, value)
                self.assertEqual(client.labels(793), labels)
                self.assertEqual(client.issue_comments(793), comments)
                self.assertEqual(self.views, ["793", "793"])

    def test_failed_reload_is_not_reused(self):
        client = self.connect()
        self.assertEqual(client.labels(793), ["bug"])
        client.add_label(793, "docs")
        self.views.clear()
        self.fault = "permission denied"
        with self.assertRaises(lead_io.GhError):
            client.labels(793)
        self.fault = None
        self.assertEqual(client.labels(793), ["bug", "docs"])
        self.assertEqual(client.issue_comments(793), ["note"])
        self.assertEqual(self.views, ["793", "793"])

    def test_offline_copy_is_not_reused(self):
        box = self.box()
        self.assertEqual(self.connect(box).issue_body(793), "old-body")
        self.issues["793"]["body"] = "new-body"
        client = self.connect(box)
        self.views.clear()
        self.fault = "HTTP 502"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(client.issue_body(793), "old-body")
        self.fault = None
        self.assertEqual(client.issue_body(793), "new-body")
        self.assertEqual(client.labels(793), ["bug"])
        self.assertEqual(self.views, ["793", "793"])

    def test_forward_same_decision_once(self):
        import lead_run

        first, second = self.connect(), self.connect()
        self.assertEqual(first.issue_comments(793), ["note"])
        self.assertIsNone(lead_run.apply_decision(second, 793, "同意補測"))
        self.views.clear()
        self.assertIsNone(lead_run.apply_decision(first, 793, "同意補測"))
        self.assertEqual(len(self.issues["793"]["comments"][1:]), 1)
        self.assertIn("793", self.views)

    def test_already_reported_sees_other_clients_final_report(self):
        import lead_run
        from test_lead_run import RESOLVED

        box = self.box()
        first, second = self.connect(), self.connect()
        runner = lead_run.Runner(first, None, None, None, RESOLVED, 793, "demo", "org/repo",
                                 box, box, box, "driver", "workspace")
        self.assertEqual(first.issue_comments(793), ["note"])
        report = handoff.skeleton("report", "supervisor", 793, 813, "a" * 40, "final-813")
        self.assertFalse(handoff.validate(handoff.parse(report)))
        second.comment(793, report)
        self.views.clear()
        self.assertTrue(runner.already_reported(793, 813))
        self.assertIn("793", self.views)

    def test_offline_already_reported_uses_saved_copy(self):
        import lead_run
        from test_lead_run import RESOLVED

        box = self.box()
        first, second = self.connect(box), self.connect(box)
        runner = lead_run.Runner(first, None, None, None, RESOLVED, 793, "demo", "org/repo",
                                 box, box, box, "driver", "workspace")
        self.assertEqual(first.issue_comments(793), ["note"])
        second.comment(793, handoff.skeleton("report", "supervisor", 793, 813, "a" * 40, "final-813"))
        self.fault = "HTTP 502"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(self.connect(box).issue_comments(793)[1:], "本機副本缺少結案留言")
            self.views.clear()
            self.assertTrue(runner.already_reported(793, 813), "離線時未以本機副本查到結案留言")
        self.assertEqual(self.views, ["793"])

    def test_same_review_round_announced_once(self):
        import lead_run
        from fake_herdr import FakeHerdr
        from test_lead_run import RESOLVED

        runners = []
        for _ in range(2):
            box = self.box()
            runner = lead_run.Runner(self.connect(box), None, None, None, RESOLVED, 793, "demo", "org/repo",
                                     box, box, box, "driver", "workspace", herdr_run=FakeHerdr(), clock=lambda: 100.0)
            runner.ctx.update(round=1, head="a" * 40, pr=813)
            runners.append(runner)
        first, second = runners
        self.assertEqual(first.io.issue_comments(793), ["note"])
        self.assertEqual(second.start_round(1)[0], 1)
        self.assertEqual(len(self.issues["793"]["comments"]), 2)
        self.views.clear()
        self.assertEqual(first.start_round(1)[0], 1)
        self.assertEqual(len(self.issues["793"]["comments"]), 2, "同一輪審查重複留言")
        self.assertEqual(self.views, ["793"])

    def test_record_same_marker_once(self):
        for method, value in (("record_lint_exempt", 800), ("record_skip_issue_lint", "既有議題")):
            with self.subTest(method=method):
                self.seed("793")
                first, second = self.connect(), self.connect()
                self.assertEqual(first.issue_comments(793), ["note"])
                self.assertTrue(getattr(second, method)(793, value))
                self.views.clear()
                getattr(first, method)(793, value)
                self.assertEqual(len(self.issues["793"]["comments"][1:]), 1)
                self.assertIn("793", self.views)

    def test_verify_reads_trusted_seam_supplement_after_build(self):
        import lead_run
        from test_lead_run import RESOLVED

        box = self.box()
        first, second = self.connect(), self.connect()
        resolved = dict(RESOLVED, accounts=dict(RESOLVED["accounts"], lead="lead"))
        runner = lead_run.Runner(first, None, None, None, resolved, 793, "demo", "org/repo",
                                 box, box, box, "driver", "workspace")
        self.assertEqual(first.issue_body(793), "old-body")
        second.comment(793, "## Test seams\n- 介面：demo.py｜抓得到：A｜抓不到：B")
        runner.ctx.update(built=True)
        self.views.clear()
        decision = runner.verify(793)["decision"]
        self.assertEqual(decision["kind"], "scope_change", decision["question"])
        self.assertIn("793", self.views)

    def test_final_task_reads_trusted_update_during_review(self):
        import lead_run
        from test_lead_run import RESOLVED

        box = self.box()
        first, second = self.connect(), self.connect()
        resolved = dict(RESOLVED, accounts=dict(RESOLVED["accounts"], lead="lead"))
        runner = lead_run.Runner(first, None, None, None, resolved, 793, "demo", "org/repo",
                                 box, box, box, "driver", "workspace")
        runner.ctx.update(round=1, head="a" * 40, pr=813)
        self.assertIn("old-body", runner.review_task("spec", 813))
        second.comment(793, "審查期間新增的補充")
        self.views.clear()
        final = runner.final_task(1, [], {})
        self.assertTrue("審查期間新增的補充" in final, "最後把關附錄缺少受信任作者的補充")
        self.assertIn("793", self.views)

    def record_twice(self, record, first_box, second_box, fault=None):
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["pr", "view"]:
                return 0, json.dumps(dict(state="CLOSED"))
            return self.run_gh(cmd, env, stdin)

        self.seed("793")
        self.fault = None
        first, second = (lead_io.LeadIO("org/repo", "lead", run=forge, box=box) for box in (first_box, second_box))
        self.assertEqual(first.issue_comments(793), ["note"])
        record(second)
        self.assertEqual(len(self.issues["793"]["comments"]), 2)
        self.views.clear()
        self.fault = fault
        with contextlib.redirect_stderr(io.StringIO()):
            record(first)
        self.assertEqual(len(self.issues["793"]["comments"]), 2, "相同記錄重複留言")
        self.assertEqual(self.views, ["793"])
        return first

    def test_lead_decision_recorded_once_with_box(self):
        shared = self.box()
        for name, boxes in (("shared", (shared, shared)), ("separate", (self.box(), self.box()))):
            with self.subTest(box=name):
                first = self.record_twice(
                    lambda c: c.record_decision(793, dict(kind="merge", summary="驗收通過")), *boxes)
                self.assertEqual(first.labels(793), ["bug"])
                self.assertEqual(self.views, ["793"])

    def test_marked_records_written_once_with_box(self):
        records = dict(
            owner=lambda c: c.record_owner_decision(793, "維持範圍"),
            abandon=lambda c: c.record_abandon(793, "不再需要", None),
            vendor=lambda c: c.record_same_vendor(793, "僅一家可用", ["角色同廠牌"]),
            ignore=lambda c: c.record_ignore_pr(793, 12),
        )
        for name, record in records.items():
            with self.subTest(record=name):
                self.record_twice(record, self.box(), self.box())

    def test_offline_duplicate_check_uses_saved_copy(self):
        records = dict(
            decision=lambda c: c.record_decision(793, dict(kind="merge", summary="驗收通過")),
            exempt=lambda c: c.record_lint_exempt(793, 800),
        )
        for name, record in records.items():
            with self.subTest(record=name):
                box = self.box()
                first = self.record_twice(record, box, box, fault="HTTP 502")
                self.fault = None
                first.flush()
                self.assertEqual(len(self.issues["793"]["comments"]), 2, "恢復連線後重複送出相同記錄")

    def test_report_checks_see_comments_from_others(self):
        report = handoff.render("決策請求", dict(
            phase="report", role="supervisor", issue=793, pr=None, head_sha="", status="blocked",
            decisions=[], blockers=["x"], next="等待 owner 決定", task_hash="esc-1"))
        for authors in ((), ("lead", "owner")):
            with self.subTest(authors=authors):
                self.seed("793")
                self.views.clear()
                client = self.connect(self.box())
                client.decision_authors = authors
                self.assertEqual(client.issue_body(793), "old-body")
                self.assertEqual(client.issue_comments(793), ["note"])
                self.assertEqual(client.issue_comment_records(793),
                                 [dict(author="owner", body="note", url="link-1")])
                self.assertEqual(self.views, ["793"])
                self.assertFalse(client.has_comment(793, "esc-1"))
                self.issues["793"]["comments"].append(dict(author="lead", body=report, url="link-2"))
                self.assertTrue(client.has_comment(793, "esc-1"))
                self.assertEqual(client.escalation_comment_url(793, "esc-1"), "link-2")
                self.issues["793"]["comments"].append(
                    dict(author="owner", body="[decision:owner-1]", url="link-3"))
                self.assertEqual(client.has_comment(793, "esc-1"), not authors)
