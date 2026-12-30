import contextlib
import hashlib
import io
import json
from _snapshot_gh import snapshot_reply
from pathlib import Path
import tempfile
import unittest

import _paths  # noqa: F401
import lead
import lead_io
import lead_run
from test_lead_io import combined_fields, issue_views


class OfflineLead(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.box = Path(tmp.name)
        self.online = False
        self.sent = []
        self.waits = []
        self.client = self.connect()

    def connect(self):
        return lead_io.LeadIO("org/repo", "lead", run=self.gh, box=str(self.box),
                              sleep=self.waits.append)

    def gh(self, cmd, env=None, stdin=None):
        if combined_fields(cmd):
            return issue_views(self.gh)(cmd, env, stdin=stdin)
        op = cmd[1:3]
        if op == ["auth", "token"]:
            return 0, "fake-token"
        if op == ["api", "user"]:
            return 0, "lead"
        if not self.online:
            return 1, "API rate limit exceeded"
        if op == ["issue", "comment"]:
            self.sent.append(stdin)
            return 0, f"https://example.org/issues/788#issuecomment-{len(self.sent)}"
        if op == ["issue", "view"] and "comments" in cmd:
            if cmd[-1] == "[.comments[].body]":
                return 0, json.dumps(self.sent)
            records = [{"body": body, "author": "lead"} for body in self.sent]
            return 0, json.dumps(records if "--jq" in cmd else {"comments": records})
        if op == ["issue", "edit"]:
            self.sent.append(cmd[cmd.index("--add-label") + 1])
            return 0, ""
        return 0, "[]"

    def handoff_body(self, ending):
        data = dict(phase="test", role="tester", issue=788, pr=None, head_sha="a" * 40,
                    status="ok", decisions=[], blockers=[], next="交由 builder 實作",
                    task_hash="226425a37dd2c4d2")
        return (f"結論：已驗證 https://example.org/issues/788\n\n{ending}\n\n"
                f"```json\n{json.dumps(data)}\n```\n")

    def test_worker_record_accepts_target_file_evidence_from_workspace(self):
        from body_lint import check_comment

        workspace = self.box
        self.box = workspace / ".box"
        self.box.mkdir()
        settings = workspace / ".herdr-tracks" / "settings"
        settings.mkdir(parents=True)
        (settings / "target_dir.json").write_text(json.dumps(dict(key="target_dir", value="src")))
        repo = workspace / "src"
        (repo / ".git").mkdir(parents=True)
        (repo / "sample.py").write_text("value = 1\n")
        body = self.handoff_body("已完成").replace("https://example.org/issues/788", "`sample.py:1`")
        with contextlib.chdir(repo):
            self.assertEqual(check_comment(body, "handoff"), [])
        self.online = True
        with contextlib.chdir(workspace):
            self.connect().worker_record(788, None, body, None, source="file-evidence")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("`sample.py:1`", self.sent[0])

    def test_outbox_preserves_handoff_lint_on_replay(self):
        from body_lint import check_comment

        self.online = True
        for source, ending in (
            ("decision", "## 決定\n- 採用 https://example.org/issues/788"),
            ("output", "## 阻擋\n- 查無檔案\n```\n$ ls missing\nNo such file\n```"),
        ):
            with self.subTest(source=source):
                body = self.handoff_body(ending)
                self.assertEqual(check_comment(body, "handoff"), [])
                for comment in ("<!-- note -->", "<!-- outbox:bad key -->"):
                    self.assertTrue(check_comment(self.handoff_body(ending + "\n" + comment), "handoff"))
                count = len(self.sent)
                for _ in range(2):
                    self.connect().worker_record(788, None, body, None, source=source)
                self.assertEqual(len(self.sent), count + 1)
                sent = self.sent[-1]
                self.assertIn(ending, sent)
                self.assertRegex(sent, r"(?m)^<!-- outbox:[0-9a-f]{64} -->$")
                self.assertEqual(check_comment(sent, "handoff"), [])


    def test_outbox_rejects_invalid_comment_before_gh_write(self):
        self.online = True

        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["pr", "view"]:
                return 0, json.dumps({"headRefOid": "a" * 40})
            if cmd[1:3] == ["pr", "review"]:
                self.sent.append(stdin)
                return 0, ""
            return self.gh(cmd, env, stdin)

        for pr, head in ((None, None), (12, "a" * 40)):
            with self.subTest(pr=pr):
                self.sent.clear()
                client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
                body = self.handoff_body("## 決定\n<!-- note -->")
                with contextlib.redirect_stderr(io.StringIO()) as errors:
                    client.worker_record(788, pr, body, head, source="invalid")
                self.assertEqual(self.sent, [])
                self.assertIn("決定只接受清單", errors.getvalue())

    def test_outbox_rejects_record_without_conclusion(self):
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["pr", "view"]:
                return 0, json.dumps({"headRefOid": "a" * 40})
            if cmd[1:3] == ["pr", "review"]:
                self.sent.append(stdin)
                return 0, ""
            return self.gh(cmd, env, stdin)

        self.online = True
        body = self.handoff_body("已完成").replace("結論：", "", 1)
        for pr, head in ((None, None), (12, "a" * 40)):
            with self.subTest(pr=pr):
                self.sent.clear()
                client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
                with contextlib.redirect_stderr(io.StringIO()) as errors:
                    client.worker_record(788, pr, body, head, source="no-conclusion")
                self.assertEqual(self.sent, [])
                self.assertIn("第一個非空白行須以「結論：」開頭", errors.getvalue())

    def test_outbox_preserves_lint_with_leading_blank_line(self):
        from body_lint import check_comment

        self.online = True
        body = "\n" + self.handoff_body("已完成")
        self.assertEqual(check_comment(body, "handoff"), [])
        for _ in range(2):
            self.connect().worker_record(788, None, body, None, source="leading-blank")
        self.assertEqual(len(self.sent), 1)
        self.assertRegex(self.sent[0], r"(?m)^<!-- outbox:[0-9a-f]{64} -->$")
        self.assertEqual(check_comment(self.sent[0], "handoff"), [])

    def test_outbox_preserves_lint_with_table_ending(self):
        from body_lint import check_comment

        self.online = True
        table = "## 驗證\n| 項目 | 結果 |\n| --- | --- |\n| 測試 | 通過 |"
        for ending in (table, table + "\n<!-- note -->"):
            with self.subTest(ending=ending):
                self.sent.clear()
                body = self.handoff_body(ending)
                self.assertEqual(check_comment(body, "handoff"), [])
                self.connect().worker_record(788, None, body, None, source="table")
                self.assertEqual(len(self.sent), 1)
                self.assertIn(ending, self.sent[0])
                self.assertEqual(check_comment(self.sent[0], "handoff"), [])

    def test_outbox_places_marker_after_first_nonblank_line_for_json(self):
        self.online = True
        body = "\n" + self.handoff_body("## 決定\n- 採用 https://example.org/issues/788")
        self.client.comment(788, body)
        self.assertEqual(len(self.sent), 1)
        self.assertRegex(self.sent[0].lstrip("\n"),
                         r"^結論：[^\n]+\n\n<!-- outbox:[0-9a-f]+ -->\n\n## 決定\n")

    def test_outbox_places_marker_first_for_json_without_conclusion(self):
        self.online = True
        block = '```json\n{"status": "ok"}\n```\n'
        for body in (block, "進度更新\n\n" + block):
            with self.subTest(body=body):
                self.sent.clear()
                self.client.comment(788, body)
                self.assertEqual(len(self.sent), 1)
                self.assertRegex(self.sent[0], r"\A<!-- outbox:[0-9a-f]+ -->\n")
                self.assertTrue(self.sent[0].endswith("\n" + body), self.sent[0])

    def test_outbox_keeps_marker_last_without_json(self):
        self.online = True
        self.client.comment(788, "結論：維持範圍\n\n依據：https://example.org/issues/788\n")
        self.assertEqual(len(self.sent), 1)
        self.assertRegex(self.sent[0], r"\A結論：維持範圍\n\n依據：https://example\.org/issues/788"
                                       r"\n\n<!-- outbox:[0-9a-f]+ -->\n\Z")

    def test_handoff_lint_treats_marker_like_other_comments(self):
        from body_lint import check_comment

        for comment in ("note", "outbox:" + "a" * 32, "outbox:" + "a" * 64):
            with self.subTest(comment=comment):
                body = self.handoff_body(
                    f"## 決定\n- 採用 https://example.org/issues/788\n\n<!-- {comment} -->")
                self.assertEqual(check_comment(body, "handoff"),
                                 ["決定只接受清單，請使用「- 項目」並縮排續行"])

    def pending(self):
        return [p for p in (self.box / "outbox").rglob("*") if p.is_file()]

    def test_first_reconnect_notifies_once(self):
        labels = []
        comments = []
        url = "https://github.com/org/repo/issues/788#issuecomment-81"

        @issue_views
        def forge(cmd, env=None, stdin=None):
            if self.online:
                if cmd[1:3] == ["issue", "comment"]:
                    comments.append(dict(author="lead", body=stdin, url=url))
                    return 0, url
                if cmd[1:3] == ["issue", "edit"]:
                    labels.append(cmd[cmd.index("--add-label") + 1])
                    return 0, ""
                if cmd[1:3] == ["issue", "view"]:
                    if "comments" in cmd:
                        return 0, json.dumps(comments)
                    if "labels" in cmd:
                        return 0, json.dumps(labels)
            return self.gh(cmd, env, stdin)

        def connect():
            client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box),
                                    sleep=self.waits.append, verifier=lambda n: dict(
                                        blocker="請確認範圍", reason="coordinator_decision"))
            client.decision_authors = {"owner"}
            return client

        self.online = True
        connect().issue_comment_records(788)
        self.online = False
        offline = lead.run_issue(788, connect())
        self.online = True
        first = lead.run_issue(788, connect())
        again = lead.run_issue(788, connect())
        notice = f"needs-coordinator #788 {url}"
        self.assertEqual([r.get("session_message") for r in (offline, first, again)], [None, notice, notice])
        self.assertEqual(len(comments), 1)

    def reporting(self, comments, labels, lose=lambda op: False):
        @issue_views
        def forge(cmd, env=None, stdin=None):
            op = cmd[1:3]
            if self.online and op in (["issue", "comment"], ["issue", "edit"]) and lose(op[1]):
                self.online = False
            if self.online:
                if op == ["issue", "comment"]:
                    url = f"https://github.com/org/repo/issues/788#issuecomment-{len(comments) + 1}"
                    comments.append(dict(author="lead", body=stdin, url=url))
                    return 0, url
                if op == ["issue", "edit"]:
                    labels.append(cmd[cmd.index("--add-label") + 1])
                    return 0, ""
                if op == ["issue", "view"] and "comments" in cmd:
                    return 0, json.dumps(comments)
                if op == ["issue", "view"] and "labels" in cmd:
                    return 0, json.dumps(labels)
            return self.gh(cmd, env, stdin)

        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box), sleep=self.waits.append,
                                verifier=lambda n: dict(blocker="請確認範圍", reason="coordinator_decision"))
        client.decision_authors = {"owner"}
        return client

    def test_uncached_offline_report_preserves_existing_remote_report(self):
        comments, labels = [], []
        self.online = True
        lead.run_issue(788, self.reporting(comments, labels))
        marker = lead.escalation_hash("coordinator_decision", "請確認範圍")
        self.assertEqual(sum(marker in comment["body"] for comment in comments), 1)

        self.box = self.box / "fresh"
        self.online = False
        lead.run_issue(788, self.reporting(comments, labels))
        self.online = True
        lead.run_issue(788, self.reporting(comments, labels))
        self.reporting(comments, labels).flush()
        self.assertEqual(sum(marker in comment["body"] for comment in comments), 1)

    def test_uncached_offline_report_flushed_before_rerun_preserves_remote_report(self):
        comments, labels = [], []
        self.online = True
        lead.run_issue(788, self.reporting(comments, labels))
        marker = lead.escalation_hash("coordinator_decision", "請確認範圍")
        self.assertEqual(sum(marker in comment["body"] for comment in comments), 1)

        self.box = self.box / "fresh"
        self.online = False
        lead.run_issue(788, self.reporting(comments, labels))
        self.online = True
        self.reporting(comments, labels).flush()
        self.assertEqual(sum(marker in comment["body"] for comment in comments), 1)

    def test_uncached_offline_report_replayed_once(self):
        comments, labels = [], []
        for _ in range(2):
            lead.run_issue(788, self.reporting(comments, labels))
        self.online = True
        self.reporting(comments, labels).flush()
        marker = lead.escalation_hash("coordinator_decision", "請確認範圍")
        self.assertEqual(sum(marker in comment["body"] for comment in comments), 1)

    def test_uncached_offline_report_queued_once_behind_other_comment(self):
        comments, labels = [], []
        self.reporting(comments, labels).comment(788, "待送留言")
        for _ in range(2):
            lead.run_issue(788, self.reporting(comments, labels))
        self.online = True
        self.reporting(comments, labels).flush()
        marker = lead.escalation_hash("coordinator_decision", "請確認範圍")
        self.assertEqual(sum(marker in comment["body"] for comment in comments), 1)

    def test_connection_lost_during_replay_notifies_after_recovery(self):
        for lost in ("comment", "edit"):
            with self.subTest(lost=lost), tempfile.TemporaryDirectory() as box:
                self.box = Path(box)
                comments, labels = [], []
                self.online = True
                self.reporting(comments, labels).issue_comment_records(788)
                self.online = False
                lead.run_issue(788, self.reporting(comments, labels))
                self.online = True
                try:
                    interrupted = lead.run_issue(788, self.reporting(comments, labels, lambda op: op == lost))
                except lead_io.GhError as exc:
                    self.assertTrue(lead_io.transient(exc))
                    interrupted = {}
                self.assertFalse(self.online)
                self.assertIsNone(interrupted.get("session_message"))
                self.online = True
                recovered = lead.run_issue(788, self.reporting(comments, labels))
                self.assertEqual(recovered.get("session_message"),
                                 "needs-coordinator #788 https://github.com/org/repo/issues/788#issuecomment-1")
                self.assertEqual(len(comments), 1)

    def test_same_report_after_decision_notifies_with_new_comment(self):
        comments, labels = [], []
        url = "https://github.com/org/repo/issues/788#issuecomment-"
        self.online = True
        before = lead.run_issue(788, self.reporting(comments, labels))
        self.assertEqual(before.get("session_message"), f"needs-coordinator #788 {url}1")
        comments.append(dict(author="owner", body="決定：維持範圍\n\n[decision:owner-1]", url=f"{url}2"))
        labels.clear()
        self.reporting(comments, labels).issue_comment_records(788)
        self.online = False
        offline = lead.run_issue(788, self.reporting(comments, labels))
        self.assertIsNone(offline.get("session_message"))
        self.online = True
        after = lead.run_issue(788, self.reporting(comments, labels))
        self.assertEqual(after.get("session_message"), f"needs-coordinator #788 {url}3")
        self.assertEqual(len(comments), 3)

    def test_uncached_offline_record_does_not_duplicate_remote_marker(self):
        for name, record in (
            ("lint-exempt", lambda c: c.record_lint_exempt(788, 900)),
            ("skip-issue-lint", lambda c: c.record_skip_issue_lint(788, "舊格式")),
        ):
            with self.subTest(name=name):
                self.sent.clear()
                self.online = True
                record(lead_io.LeadIO("org/repo", "lead", run=self.gh, box=str(self.box / name)))
                self.assertEqual(len(self.sent), 1)
                self.online = False
                with tempfile.TemporaryDirectory() as fresh:
                    def connect():
                        return lead_io.LeadIO("org/repo", "lead", run=self.gh, box=fresh,
                                              sleep=self.waits.append)

                    connect().comment(788, "待送留言")
                    try:
                        record(connect())
                    except lead_io.GhError as exc:
                        self.assertTrue(lead_io.transient(exc))
                    self.online = True
                    connect().flush()
                    record(connect())
                    self.assertEqual(sum(f"herdr-tracks:{name}:" in body for body in self.sent), 1)

    def test_pending_record_restart(self):
        for offline in (False, True):
            with self.subTest(offline=offline):
                self.sent.clear()
                self.online = True
                self.connect().issue_comments(788)
                self.online = False
                self.connect().record_lint_exempt(788, 900)
                self.online = not offline
                self.connect().record_lint_exempt(788, 900)
                self.online = True
                self.connect().flush()
                self.assertEqual(sum("issue_lint_since" in body for body in self.sent), 1)

    def test_pending_report_restart(self):
        self.online = True
        self.client.issue_comment_records(788)
        self.online = False
        question = "請確認範圍"
        for client in (self.client, self.connect()):
            client.decision_authors = {"owner"}
            lead._escalate(788, client, dict(kind="coordinator_decision", question=question))
        self.online = True
        self.connect().flush()
        marker = lead.escalation_hash("coordinator_decision", question)
        self.assertEqual(sum(marker in body for body in self.sent), 1)

    def test_account_failure_preserves_order(self):
        for failure in ("token", "HTTP 401: Bad credentials"):
            with self.subTest(failure=failure):
                def forge(cmd, env=None, stdin=None):
                    if failure == "token" and cmd[1:3] == ["auth", "token"]:
                        return 1, "no token"
                    if failure != "token" and cmd[1:3] == ["issue", "view"]:
                        return 1, failure
                    return self.gh(cmd, env, stdin)

                self.sent.clear()
                self.online = False
                self.connect().comment(788, "first")
                self.connect().comment(789, "second")
                self.online = True
                client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
                with contextlib.redirect_stderr(io.StringIO()) as warning:
                    try:
                        client.flush()
                    except lead_io.AccountError as exc:
                        print(exc, file=warning)
                count = len(self.pending())
                self.connect().flush()
                self.assertEqual(count, 2)
                self.assertRegex(warning.getvalue(), "帳號|token|401|憑證")
                self.assertEqual([body.splitlines()[-1] for body in self.sent], ["first", "second"])

    def test_graphql_eof_replay(self):
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["issue", "comment"]:
                return 1, 'Post "https://api.github.com/graphql": EOF'
            return self.gh(cmd, env, stdin)

        self.online = True
        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
        client.comment(788, "retry-me")
        self.assertEqual(len(self.pending()), 1)
        self.connect().flush()
        self.assertEqual([body.splitlines()[-1] for body in self.sent], ["retry-me"])

    def test_merge_retry_records_decision_once(self):
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["pr", "list"]:
                return 1, "network timeout"
            return self.gh(cmd, env, stdin)

        self.online = True
        binding = dict(repo="org/repo", pr=800, base="agent", head_sha="a" * 40)
        decision = dict(kind="merge", summary="驗收通過，合併變更")
        verified = dict(gates_ok=True, review="pass", binding=binding, decision=decision)
        for _ in range(2):
            client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box),
                                    sleep=self.waits.append, verifier=lambda issue: verified)
            with self.assertRaisesRegex(lead_io.GhError, "network timeout"):
                lead.run_issue(788, client)
        self.assertEqual(sum(decision["summary"] in body for body in self.sent), 1)

    def unsent(self, online=True):
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["issue", "comment"]:
                return 1, "connection reset by peer"
            if cmd[1:3] == ["pr", "view"]:
                return 0, json.dumps(dict(state="CLOSED"))
            return self.gh(cmd, env, stdin)

        self.online = online
        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box), sleep=self.waits.append)
        client.decision_authors = {"lead"}
        return client

    def test_every_marked_record_checks_queue(self):
        records = dict(
            coordinator=lambda c, n: self.assertIsNone(lead_run.apply_decision(c, n, "維持範圍")),
            owner=lambda c, n: self.assertIsNone(lead_run.apply_decision(c, n, "維持範圍", by="owner")),
            owner_record=lambda c, n: c.record_owner_decision(n, "維持範圍"),
            ignore=lambda c, n: c.record_ignore_pr(n, 12),
            abandon=lambda c, n: c.record_abandon(n, "不再需要", None),
            skip=lambda c, n: c.record_skip_issue_lint(n, "舊格式"),
            vendor=lambda c, n: c.record_same_vendor(n, "僅一家可用", ["角色同廠牌"]),
        )
        for name, record in records.items():
            with self.subTest(record=name):
                self.sent.clear()
                targets = []

                def forge(cmd, env=None, stdin=None):
                    if cmd[1:3] == ["issue", "comment"]:
                        targets.append(cmd[3])
                    return self.gh(cmd, env, stdin)

                for issue in (788, 789, 788, 789):
                    record(self.unsent(), issue)
                lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box)).flush()
                self.assertEqual(targets, ["788", "789"])

    def test_merge_decision_survives_outage_once(self):
        binding = dict(repo="org/repo", pr=800, base="agent", head_sha="a" * 40)
        decision = dict(kind="merge", summary="驗收通過，合併變更")
        verified = dict(gates_ok=True, review="pass", binding=binding, decision=decision)

        for delivered in (False, True):
            with self.subTest(delivered=delivered):
                def forge(cmd, env=None, stdin=None):
                    if cmd[1:3] == ["pr", "list"]:
                        self.online = False
                        return 1, "network timeout"
                    if cmd[1:3] == ["issue", "comment"] and not delivered:
                        return 1, "network timeout"
                    return self.gh(cmd, env, stdin)

                self.sent.clear()
                self.online = True
                self.connect().issue_comments(788)
                self.connect().issue_comment_records(788)
                for _ in range(2):
                    client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box),
                                            sleep=self.waits.append, verifier=lambda issue: verified)
                    with self.assertRaises(lead_io.GhError) as raised:
                        lead.run_issue(788, client)
                    self.assertTrue(lead_io.transient(raised.exception))
                self.online = True
                self.connect().flush()
                self.assertEqual(sum(decision["summary"] in body for body in self.sent), 1)

    def test_queued_decision_reopens_same_report(self):
        question = "請確認範圍"
        marker = lead.escalation_hash("coordinator_decision", question)

        def report():
            lead._escalate(788, self.unsent(), dict(kind="coordinator_decision", question=question))

        report()
        report()
        self.assertIsNone(lead_run.apply_decision(self.unsent(), 788, "維持範圍"))
        report()
        report()
        self.connect().flush()
        kinds = ["report" if marker in body else "decision" for body in self.sent
                 if marker in body or "[decision:" in body]
        self.assertEqual(kinds, ["report", "decision", "report"])

    def test_credential_loss_keeps_new_comment(self):
        def lead_token(cmd):
            return (1, "no token") if cmd[1:3] == ["auth", "token"] else None

        def role_token(cmd):
            return (1, "no token") if cmd[1:3] == ["auth", "token"] and cmd[-1] == "tester" else None

        def rejected(cmd):
            if cmd[1:3] == ["issue", "comment"]:
                return 1, "HTTP 401: Bad credentials (https://api.github.com/graphql)"
            return None

        for fault in (lead_token, role_token, rejected):
            with self.subTest(fault=fault.__name__):
                self.sent.clear()
                self.online = False
                self.connect().worker_record(788, None, self.handoff_body("first"), None, "tester")
                self.connect().comment(789, "second")
                self.online = True
                client = lead_io.LeadIO("org/repo", "lead", box=str(self.box), sleep=self.waits.append,
                                        run=lambda cmd, env=None, stdin=None: fault(cmd) or self.gh(cmd, env, stdin))
                with contextlib.redirect_stderr(io.StringIO()) as warning:
                    try:
                        client.comment(788, "third")
                    except lead_io.AccountError as exc:
                        print(exc, file=warning)
                kept = len(self.pending())
                self.connect().flush()
                self.assertEqual(kept, 3)
                self.assertRegex(warning.getvalue(), "帳號|token|401|憑證")
                self.assertEqual(len(self.sent), 3)
                for text, body in zip(("first", "second", "third"), self.sent):
                    self.assertIn(text, body.splitlines())

    def test_label_lookup_uses_labels(self):
        @issue_views
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["issue", "view"] and "labels" in cmd:
                return 0, json.dumps({"needs-decision": False})
            return self.gh(cmd, env, stdin)

        self.online = True
        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
        self.assertEqual(client.labels(788), [])
        self.assertFalse(client.has_label(788, "needs-decision"))

    def test_repeat_report_after_decision(self):
        self.online = True
        first = self.client.comment(788, "請決定範圍")
        self.assertTrue(first)
        self.sent.append("決定：維持範圍")
        second = self.connect().comment(788, "請決定範圍")
        self.assertTrue(second)
        self.assertNotEqual(first, second)
        self.assertEqual(sum("請決定範圍" in body for body in self.sent), 2)

    def test_stale_review_allows_verification(self):
        def forge(cmd, env=None, stdin=None):
            if self.online and cmd[1:3] == ["pr", "view"]:
                return 0, json.dumps(dict(headRefOid="b" * 40, number=12))
            self.assertNotEqual(cmd[1:3], ["pr", "review"])
            return self.gh(cmd, env, stdin)

        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
        client.worker_record(788, 12, self.handoff_body("obsolete-review"), "a" * 40)
        client.comment(788, "next-stage")
        self.online = True
        with contextlib.redirect_stderr(io.StringIO()) as warning:
            try:
                binding = client.pr_binding(12)
            except lead_io.StaleVerificationError as exc:
                self.fail(str(exc))
        self.assertIn("12", warning.getvalue())
        self.assertEqual(binding["head_sha"], "b" * 40)
        self.assertIn("next-stage", self.sent[0])
        self.assertFalse(self.pending())
        self.assertTrue(any("obsolete-review" in p.read_text()
                            for p in (self.box / "stale-reviews").iterdir()))

    def test_permanent_failure_isolated(self):
        attempts = []

        def forge(cmd, env=None, stdin=None):
            if self.online and cmd[1:3] == ["issue", "comment"] and "bad-entry" in stdin:
                attempts.append(cmd[3])
                return 1, "HTTP 422: Validation Failed"
            return self.gh(cmd, env, stdin)

        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
        client.comment(788, "bad-entry")
        client.comment(788, "same-issue")
        client.comment(789, "other-issue")
        self.online = True
        with contextlib.redirect_stderr(io.StringIO()) as warning:
            try:
                client.flush()
                client.flush()
            except lead_io.GhError as exc:
                self.fail(str(exc))
        self.assertIn("788", warning.getvalue())
        self.assertEqual(attempts, ["788"])
        self.assertEqual([s.splitlines()[-1] for s in self.sent], ["same-issue", "other-issue"])
        self.assertFalse(self.pending())
        self.assertTrue(any("bad-entry" in p.read_text() for p in self.box.rglob("*") if p.is_file()))

    def test_missing_final_handoff_blocks_merge(self):
        import test_lead_run as fixture

        head = "a" * 40
        record = dict(phase="review", role="reviewer", issue=7, pr=12, head_sha=head, status="ok",
                      decisions=[], blockers=[], next="完成", task_hash="1" * 16)
        review = dict(author=dict(login="rev"), body=f"```json\n{json.dumps(record)}\n```")

        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] in (["pr", "view"], ["api", "graphql"]):
                return 0, snapshot_reply(cmd[1:], dict(commits=[dict(oid=head)], reviews=[review]))
            if cmd[1:3] == ["api", f"repos/org/repo/commits/{head}"]:
                return 0, json.dumps({"commit": {"message": "docs(x): 說明（#7）"}, "files": []})
            if "/statuses?" in cmd[-1]:
                return 0, json.dumps([[dict(context="full-suite", creator=dict(login="fin"),
                                            state="success", description="test --all (exit 0) tests=5")]])
            return self.gh(cmd, env, stdin)

        self.online = True
        resolved = dict(fixture.RESOLVED, chain=dict(final_review=True),
                        accounts=dict(fixture.RESOLVED["accounts"], final_reviewer="fin"))
        runner, _, _ = fixture.make(str(self.box), resolved=resolved)
        runner.io = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
        runner.snapshot = lambda pr: lead_run.fetch_snapshot(runner.io, "org/repo", pr)
        review["author"]["login"] = "fin"
        self.assertIsNone(runner.handoff_problem(12, head))
        review["author"]["login"] = "rev"
        self.assertTrue(runner.handoff_problem(12, head))

    def test_worker_tokens_survive_replay(self):
        import test_lead_run as fixture

        head = "a" * 40
        writes = []

        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["auth", "token"]:
                return 0, "fake-" + cmd[-1]
            if cmd[1:3] == ["api", "user"]:
                return 0, env["GH_TOKEN"].removeprefix("fake-")
            if self.online and cmd[1:3] == ["pr", "view"]:
                return 0, json.dumps(dict(headRefOid=head))
            if self.online and cmd[1:3] in (["pr", "comment"], ["pr", "review"]):
                writes.append((cmd[2], env["GH_TOKEN"]))
                return 0, ""
            return self.gh(cmd, env, stdin)

        def worker(argv):
            name = argv[argv.index("--name") + 1]
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            schema = json.loads(Path(argv[argv.index("--schema-file") + 1]).read_text())
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            axis = "tester" if "tester" in name else "spec"
            (self.box / f"{name}.{digest}.comment.md").write_text(self.handoff_body(axis))
            return 0, json.dumps(fixture.ok(fixture.finding(axis, checks=[]))[1])

        def connect():
            return lead_io.LeadIO("org/repo", "lead-acct", run=forge, box=str(self.box))

        self.online = True
        runner, _, _ = fixture.make(str(self.box), box=str(self.box), drive=worker, repo="org/repo")
        runner.io = connect()
        runner.ctx.update(pr=12, head=head, round=1, gate_redo=[
            dict(axis=axis, round=1, head=head, errors=["缺欄位"]) for axis in ("tester", "spec")])
        runner.review_task("tester", 12)
        self.online = False
        runner.fix(7, "補交接")
        self.online = True
        connect().flush()
        self.assertEqual(writes, [("comment", "fake-tst"), ("review", "fake-rev")])

    def test_uncached_comments_delay_task(self):
        import test_lead_run as fixture

        @issue_views
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["issue", "view"] and "body" in cmd:
                return 0, fixture.GOOD_ISSUE
            if self.online and cmd[1:3] == ["issue", "view"] and "comments" in cmd:
                return 0, json.dumps([dict(author="adm", body="補充需求-788")])
            return self.gh(cmd, env, stdin)

        runner, _, _ = fixture.make(str(self.box), box=str(self.box), repo="org/repo")
        runner.io = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box), sleep=self.waits.append)
        with self.assertRaises((lead_io.GhError, lead_run.Waiting)):
            runner.build_task()
        self.online = True
        self.assertIn("補充需求-788", runner.build_task())

    def test_uncached_body_delays_task(self):
        import test_lead_run as fixture

        @issue_views
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["issue", "view"] and "comments" in cmd:
                return 0, json.dumps([dict(author="adm", body="補充需求-788")])
            if self.online and cmd[1:3] == ["issue", "view"] and "body" in cmd:
                return 0, fixture.GOOD_ISSUE.replace("做 demo", "本機目標-788")
            return self.gh(cmd, env, stdin)

        runner, _, _ = fixture.make(str(self.box), box=str(self.box), repo="org/repo")
        runner.io = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box), sleep=self.waits.append)
        with self.assertRaises((lead_io.GhError, lead_run.Waiting)):
            runner.build_task()
        self.online = True
        task = runner.build_task()
        self.assertIn("本機目標-788", task)
        self.assertIn("補充需求-788", task)

    def test_corrupt_entry_isolated(self):
        self.client.comment(788, "broken-entry")
        broken = self.pending()[0]
        self.client.comment(789, "other-issue")
        broken.write_text('{"issue":788,')
        self.online = True
        with contextlib.redirect_stderr(io.StringIO()) as warning:
            try:
                self.connect().flush()
            except ValueError as exc:
                self.fail(str(exc))
        self.assertIn(broken.name, warning.getvalue())
        self.assertEqual([body.splitlines()[-1] for body in self.sent], ["other-issue"])
        self.assertFalse(self.pending())
        self.assertTrue(any(p.read_bytes() == b'{"issue":788,' for p in self.box.rglob("*") if p.is_file()))

    def test_queued_same_text_sent_once_each(self):
        lost = []

        def lossy(cmd, env=None, stdin=None):
            if self.online and cmd[1:3] == ["issue", "comment"] and not lost:
                lost.append(stdin)
                self.sent.append(stdin)
                return 1, "connection reset by peer"
            return self.gh(cmd, env, stdin)

        client = lead_io.LeadIO("org/repo", "lead", run=lossy, box=str(self.box))
        for body in ("請決定範圍", "決定：維持範圍", "請決定範圍"):
            client.comment(788, body)
        self.online = True
        client.comment(788, "next-stage")
        client.comment(788, "last-stage")
        self.assertEqual([body.splitlines()[-1] for body in self.sent],
                         ["請決定範圍", "決定：維持範圍", "請決定範圍", "next-stage", "last-stage"])
        self.assertFalse(self.pending())

    def test_label_conflict_keeps_queue_moving(self):
        @issue_views
        def forge(cmd, env=None, stdin=None):
            if self.online and cmd[1:3] == ["issue", "view"] and "labels" in cmd:
                return 0, json.dumps(["needs-decision"])
            return self.gh(cmd, env, stdin)

        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
        client.add_label(788, "needs-triage")
        client.comment(789, "other-issue")
        self.online = True
        with contextlib.redirect_stderr(io.StringIO()) as warning:
            try:
                client.flush()
            except ValueError as exc:
                self.fail(str(exc))
        self.assertRegex(warning.getvalue(), r"(?<![0-9a-f])788(?![0-9a-f])")
        self.assertEqual([body.splitlines()[-1] for body in self.sent], ["other-issue"])
        self.assertFalse(self.pending())
        self.assertTrue(any("needs-triage" in p.read_text() for p in self.box.rglob("*") if p.is_file()))

    def test_rejected_pr_comment_names_owner_issue(self):
        def forge(cmd, env=None, stdin=None):
            if self.online and cmd[1:3] == ["pr", "comment"]:
                return 1, "HTTP 422: Validation Failed"
            return self.gh(cmd, env, stdin)

        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
        client.worker_record(788, 12, self.handoff_body("worker-handoff"), None)
        self.online = True
        with contextlib.redirect_stderr(io.StringIO()) as warning:
            try:
                client.flush()
            except lead_io.GhError as exc:
                warning.write(str(exc))
        self.assertRegex(warning.getvalue(), r"(?<![0-9a-f])788(?![0-9a-f])")
        self.assertFalse(self.pending())
        self.assertTrue(any("worker-handoff" in p.read_text() for p in self.box.rglob("*") if p.is_file()))

    def test_online_outdated_review_is_kept(self):
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["pr", "view"]:
                return 0, json.dumps(dict(headRefOid="b" * 40, number=12))
            self.assertNotEqual(cmd[1:3], ["pr", "review"])
            return self.gh(cmd, env, stdin)

        self.online = True
        client = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box))
        with contextlib.redirect_stderr(io.StringIO()) as warning:
            try:
                client.worker_record(788, 12, self.handoff_body("obsolete-review"), "a" * 40)
            except lead_io.StaleVerificationError as exc:
                self.fail(str(exc))
        self.assertIn("PR #12", warning.getvalue())
        self.assertFalse(self.pending())
        self.assertTrue(any("obsolete-review" in p.read_text() for p in self.box.rglob("*") if p.is_file()))

    def test_final_review_uses_own_account_once(self):
        import test_lead_run as fixture

        head = "a" * 40
        writes = []

        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["auth", "token"]:
                return 0, "fake-" + cmd[-1]
            if cmd[1:3] == ["api", "user"]:
                return 0, env["GH_TOKEN"].removeprefix("fake-")
            if cmd[1:3] == ["pr", "view"]:
                return 0, json.dumps(dict(headRefOid=head))
            if "repos/org/repo/pulls/12/reviews" in cmd:
                return 0, "\n".join(body for _, _, body in writes)
            if cmd[1:3] in (["pr", "comment"], ["pr", "review"]):
                writes.append((cmd[2], env["GH_TOKEN"], stdin))
                return 0, ""
            return self.gh(cmd, env, stdin)

        def worker(argv):
            name = argv[argv.index("--name") + 1]
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            schema = json.loads(Path(argv[argv.index("--schema-file") + 1]).read_text())
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            (self.box / f"{name}.{digest}.comment.md").write_text(self.handoff_body("final-handoff"))
            return 0, json.dumps(fixture.ok(dict(verdict="pass", fixes=[], summary="可合併"))[1])

        self.online = True
        resolved = dict(fixture.RESOLVED, chain=dict(final_review="claude"),
                        accounts=dict(fixture.RESOLVED["accounts"], final_reviewer="fin"))
        for _ in range(2):
            runner, _, _ = fixture.make(str(self.box), box=str(self.box), drive=worker, repo="org/repo",
                                        resolved=resolved)
            runner.io = lead_io.LeadIO("org/repo", "lead-acct", run=forge, box=str(self.box))
            runner.ctx.update(pr=12, head=head, round=1, gate_redo=[
                dict(axis="final", round=1, head=head, errors=["缺欄位"])])
            runner.fix(7, "補交接")
        self.assertEqual([(op, token) for op, token, _ in writes], [("review", "fake-fin")])

    def test_unread_seam_supplement_waits(self):
        import test_lead_run as fixture

        seam = "## Test seams\n- 介面：介面X.py｜抓得到：A｜抓不到：B\n\n"
        body = fixture.GOOD_ISSUE.replace(seam, "")
        self.assertNotIn("Test seams", body)

        @issue_views
        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["issue", "view"] and "body" in cmd:
                return 0, body
            if self.online and cmd[1:3] == ["issue", "view"] and "comments" in cmd:
                return 0, json.dumps([dict(author="adm", body=seam)])
            return self.gh(cmd, env, stdin)

        runner, drive, _ = fixture.make(str(self.box), box=str(self.box), repo="org/repo")
        drive.on("builder", (5, {"status": "running", "agent_status": "working"}))
        runner.io = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box), sleep=self.waits.append)
        result = None
        with contextlib.suppress(lead_io.GhError, lead_run.Waiting):
            result = runner.verify(7)
        self.assertIsNone(result)
        self.assertEqual(drive.calls, [])
        self.online = True
        with self.assertRaises(lead_run.Waiting):
            runner.verify(7)
        self.assertEqual(len(drive.calls), 1)

    def test_connecting_error_allows_work_and_ordered_recovery(self):
        def disconnected(cmd, env=None, stdin=None):
            if cmd[1] == "issue":
                return 1, "error connecting to api.github.com"
            return self.gh(cmd, env, stdin)

        client = lead_io.LeadIO("org/repo", "lead", run=disconnected, box=str(self.box))
        steps = []

        def work():
            client.add_label(788, "review-stage")
            steps.append("review")
            client.comment(788, "review-complete")
            return {"status": "ok"}

        result = lead._guarded(788, client, work)
        self.assertEqual(steps, ["review"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(self.pending()), 2)
        self.online = True
        self.connect().comment(788, "next-stage")
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.sent[0], "review-stage")
        self.assertIn("review-complete", self.sent[1])
        self.assertIn("next-stage", self.sent[2])
        self.assertFalse(self.pending())

    def test_offline_records_allow_local_work(self):
        steps = []

        def work():
            self.client.comment(788, "red-stage")
            steps.append("green")
            self.client.add_label(788, "review-stage")
            steps.append("review")
            return {"status": "ok"}

        result = lead._guarded(788, self.client, work)
        self.assertEqual(steps, ["green", "review"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(self.pending()), 2)
        data = [json.loads(p.read_text()) for p in self.pending()]
        for marker in ("red-stage", "review-stage"):
            self.assertTrue(any(marker in str(row) and "788" in str(row) for row in data))

    def test_recovery_preserves_order_without_duplicates(self):
        def lost_reply(cmd, env=None, stdin=None):
            if cmd[1:3] == ["issue", "comment"] and not self.sent:
                self.sent.append(stdin)
                return 1, "connection reset by peer"
            return self.gh(cmd, env, stdin)

        client = lead_io.LeadIO("org/repo", "lead", run=lost_reply, box=str(self.box))
        for marker in ("stage-a", "stage-b", "stage-c"):
            with contextlib.suppress(lead_io.GhError):
                client.comment(788, marker)
        self.online = True
        self.connect().comment(788, "stage-d")
        self.connect().comment(788, "stage-e")
        self.assertEqual(len(self.sent), 5, self.sent)
        for body, stage in zip(self.sent, "abcde"):
            self.assertIn("stage-" + stage, body)
        self.assertFalse(self.pending())

    def test_failed_upload_stays_queued_and_keeps_order(self):
        blocked = {"stage-b"}

        def flaky(cmd, env=None, stdin=None):
            if cmd[1:3] == ["issue", "comment"] and any(m in (stdin or "") for m in blocked):
                return 1, "API rate limit exceeded"
            return self.gh(cmd, env, stdin)

        for marker in ("stage-a", "stage-b"):
            with contextlib.suppress(lead_io.GhError):
                self.client.comment(788, marker)
        self.online = True
        with contextlib.suppress(lead_io.GhError):
            lead_io.LeadIO("org/repo", "lead", run=flaky, box=str(self.box)).comment(788, "stage-c")
        self.assertTrue(self.pending())
        blocked.clear()
        self.connect().comment(788, "stage-d")
        self.assertEqual(len(self.sent), 4, self.sent)
        for body, stage in zip(self.sent, "abcd"):
            self.assertIn("stage-" + stage, body)
        self.assertFalse(self.pending())

    def test_queued_label_uploads_between_comments(self):
        with contextlib.suppress(lead_io.GhError):
            self.client.comment(788, "stage-a")
        with contextlib.suppress(lead_io.GhError):
            self.client.add_label(788, "review-stage")
        with contextlib.suppress(lead_io.GhError):
            self.client.comment(788, "stage-b")
        self.online = True
        self.connect().comment(788, "stage-c")
        self.assertEqual(len(self.sent), 4, self.sent)
        self.assertIn("stage-a", self.sent[0])
        self.assertEqual(self.sent[1], "review-stage")
        self.assertIn("stage-b", self.sent[2])
        self.assertIn("stage-c", self.sent[3])
        self.assertFalse(self.pending())

    def test_required_read_uploads_queue_first(self):
        calls = []

        def recording(cmd, env=None, stdin=None):
            op = cmd[1:3]
            if self.online and op in (["issue", "comment"], ["pr", "view"]):
                calls.append(" ".join(op))
            if self.online and op == ["pr", "view"]:
                return 0, json.dumps({"number": 12, "state": "OPEN", "baseRefName": "agent",
                                      "headRefOid": "b" * 40, "headRefName": "fix/788-x"})
            return self.gh(cmd, env, stdin)

        with contextlib.suppress(lead_io.GhError):
            self.client.comment(788, "stage-a")
        self.online = True
        client = lead_io.LeadIO("org/repo", "lead", run=recording, box=str(self.box))
        binding = client.pr_binding(12)
        self.assertEqual(binding["head_sha"], "b" * 40)
        self.assertIn("issue comment", calls)
        self.assertLess(calls.index("issue comment"), calls.index("pr view"), calls)
        self.assertEqual(len(self.sent), 1, self.sent)
        self.assertIn("stage-a", self.sent[0])
        self.assertFalse(self.pending())

    def test_connecting_error_waits_for_required_read(self):
        import test_lead_run as fixture

        class ReadIO(fixture.FakeIO):
            attempts = 0

            def pr_binding(self, pr):
                self.attempts += 1
                if self.attempts == 1:
                    raise lead_io.GhError("error connecting to api.github.com")
                return dict(repo="o/r", pr=pr, head_sha="a" * 40,
                            base="changed-base", head_ref="feat/7-demo")

        forge = ReadIO()
        runner, drive, _ = fixture.make(str(self.box), io=forge)
        drive.on("builder", fixture.ok(fixture.GOOD_BUILD))
        with self.assertRaises(lead_run.Waiting):
            runner.verify(7)
        self.assertEqual(forge.calls, [])
        self.assertIn("changed-base", runner.verify(7)["feedback"])
        self.assertEqual(forge.attempts, 2)
        self.assertEqual(len(drive.calls), 1)

    def test_required_read_waits_then_retries(self):
        import test_lead_run as fixture

        class ReadIO(fixture.FakeIO):
            attempts = 0

            def pr_binding(self, pr):
                self.attempts += 1
                if self.attempts == 1:
                    raise lead_io.GhError("API rate limit exceeded")
                return dict(repo="o/r", pr=pr, head_sha="a" * 40,
                            base="wrong-base", head_ref="feat/7-demo")

        forge = ReadIO()
        runner, drive, _ = fixture.make(str(self.box), io=forge)
        drive.on("builder", fixture.ok(fixture.GOOD_BUILD))
        with self.assertRaises(lead_run.Waiting):
            runner.verify(7)
        self.assertEqual(forge.calls, [])
        result = runner.verify(7)
        self.assertEqual(forge.attempts, 2)
        self.assertIn("wrong-base", result["feedback"])
        self.assertEqual(len(drive.calls), 1)

    def test_worker_handoff_and_review_are_queued_and_replayed_in_order(self):
        import test_lead_run as fixture

        head = "a" * 40
        sent = []

        def forge(cmd, env=None, stdin=None):
            op = cmd[1:3]
            if self.online and op in (["pr", "comment"], ["pr", "review"]):
                path = cmd[cmd.index("--body-file") + 1]
                sent.append((op[1], cmd[3], stdin if path == "-" else Path(path).read_text()))
                return 0, "https://github.com/org/repo/pull/12#issuecomment-1"
            if self.online and op == ["pr", "view"] and "headRefOid" in " ".join(cmd):
                return 0, json.dumps(dict(headRefOid=head, state="OPEN", url="https://github.com/org/repo/pull/12"))
            if self.online and "repos/org/repo/pulls/12/reviews" in cmd:
                if not any(op == "review" for op, _, _ in sent):
                    return 0, "" if "--jq" in cmd else "[]"
                return 0, json.dumps(dict(login="lead", commit_id=head, html_url="https://github.com/org/repo/pull/12"))
            return self.gh(cmd, env, stdin)

        def connect():
            return lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box), sleep=self.waits.append)

        def worker(argv):
            name = argv[argv.index("--name") + 1]
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            schema = json.loads(Path(argv[argv.index("--schema-file") + 1]).read_text())
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            axis = "tester" if "tester" in name else "spec"
            result = fixture.finding(axis, checks=[])
            prefix = self.box / f"{name}.{digest}"
            Path(f"{prefix}.result.json").write_text(json.dumps(result))
            block = task.rsplit("```json", 1)[1].split("```")[0]
            record = dict(json.loads(block), status="ok", next="完成")
            body = f"結論：{axis}-r1 local-{axis} https://example.org/issues/7\n\n```json\n{json.dumps(record)}\n```"
            Path(f"{prefix}.comment.md").write_text(body)
            return 0, json.dumps(fixture.ok(result)[1])

        runner, _, _ = fixture.make(str(self.box), box=str(self.box), drive=worker, repo="org/repo")
        runner.io = connect()
        runner.ctx.update(pr=12, head=head, round=1, gate_redo=[
            dict(axis=axis, round=1, head=head, errors=["缺欄位"]) for axis in ("tester", "spec")])
        runner.fix(7, "補交接")
        queued = [p.read_text() for p in self.pending()]
        for marker in ("local-tester", "local-spec"):
            self.assertEqual(sum(marker in row for row in queued), 1, queued)
        self.online = True
        connect().comment(7, "resume")
        connect().comment(7, "again")
        self.assertEqual([(op, pr) for op, pr, _ in sent], [("comment", "12"), ("review", "12")])
        self.assertIn("local-tester", sent[0][2])
        self.assertIn("local-spec", sent[1][2])
        self.assertFalse(self.pending())

    def test_corruption_is_reported_and_preserved(self):
        with contextlib.suppress(lead_io.GhError):
            self.client.comment(788, "pending")
        folder = self.box / "outbox"
        folder.mkdir(exist_ok=True)
        path = next(iter(self.pending()), folder / "788-001.json")
        path.write_text('{"issue":788,')
        self.online = True
        warning = io.StringIO()
        with contextlib.redirect_stderr(warning):
            try:
                self.connect().comment(788, "next")
            except (lead_io.GhError, ValueError) as exc:
                warning.write(str(exc))
        self.assertRegex(warning.getvalue(), r"(?i)outbox|佇列|損毀|損壞|json|788-001")
        self.assertTrue(any(p.read_bytes() == b'{"issue":788,' for p in self.box.rglob("*") if p.is_file()))

    def worker_tasks(self):
        import test_lead_run as fixture

        class ContextIO(fixture.FakeIO):
            def issue_comments(self, n):
                return ["補充需求-788"]

            def issue_comment_records(self, n):
                return [{"body": "補充需求-788", "author": "adm"}]

        forge = ContextIO(body=fixture.GOOD_ISSUE.replace("做 demo", "本機目標-788"))
        runner, _, _ = fixture.make(str(self.box), io=forge)
        yield "builder", runner.build_task()
        yield "writer", runner.writer_task({"order": 1, "gh_user": "writer"}, None)
        runner.ctx.update(round=1, head="a" * 40, pr=12)
        for axis in ("tester", "spec", "standards"):
            yield axis, runner.review_task(axis, 12)

    def test_worker_gets_issue_context_locally(self):
        for role, task in self.worker_tasks():
            with self.subTest(role=role):
                self.assertTrue("本機目標-788" in task and "補充需求-788" in task, role)
                self.assertNotIn("先用 gh issue view", task)

    def test_worker_leaves_publication_to_lead(self):
        for role, task in self.worker_tasks():
            with self.subTest(role=role):
                for instruction in ("再以 --body-file", "post_review.py --pr", "gh pr review --comment",
                                    "gh issue comment", "gh pr comment"):
                    self.assertFalse(instruction in task, instruction)
                self.assertIn("留言檔", task)
                self.assertIn("結果檔", task)
                self.assertRegex(task, r"lead[^。\n]*(?:佇列|補送|送出|上傳|發布|發佈)")

    def test_final_and_redo_tasks_leave_publication_to_lead(self):
        import test_lead_run as fixture

        runner, _, _ = fixture.make(str(self.box))
        runner.ctx.update(round=2, head="a" * 40, pr=12)
        tasks = {"tester": runner.review_task("tester", 12), "final": runner.final_task(2, [], {}),
                 "redo_tester": runner.redo_handoff_task("tester", 2, ["缺欄位"]),
                 "redo_final": runner.redo_handoff_task("final", 2, ["缺欄位"])}
        for role, task in tasks.items():
            with self.subTest(role=role):
                for instruction in ("再以 --body-file", "post_review.py --pr", "gh pr review --comment",
                                    "gh issue comment", "gh pr comment"):
                    self.assertFalse(instruction in task, instruction)
                self.assertNotRegex(task, r"在 PR (?:補|留|送)|留言記錄在 PR")
                self.assertIn("留言檔", task)
                self.assertRegex(task, r"lead[^。\n]*(?:佇列|補送|送出|上傳|發布|發佈)")

    def context_runner(self):
        import test_lead_run as fixture

        class ChangingIO(fixture.FakeIO):
            offline = False

            def issue_body(self, n):
                if self.offline:
                    raise lead_io.GhError("connection reset by peer")
                return super().issue_body(n)

            def issue_comment_records(self, n):
                if self.offline:
                    raise lead_io.GhError("connection reset by peer")
                return list(self.records)

        forge = ChangingIO(body=fixture.GOOD_ISSUE.replace("做 demo", "本機目標-788"))
        forge.records = [dict(author="adm", body="首次補充-788")]
        runner, _, _ = fixture.make(str(self.box), io=forge)
        return runner, forge

    def test_same_round(self):
        runner, forge = self.context_runner()
        runner.ctx.update(round=1, head="a" * 40, pr=12)
        first = runner.review_task("spec", 12)
        forge.records.append(dict(author="adm", body="後續補充-788"))
        again = runner.review_task("spec", 12)
        self.assertEqual(first, again)
        self.assertTrue("首次補充-788" in again, "同輪缺少首次補充")
        self.assertNotIn("後續補充-788", again)

    def test_next_phase(self):
        runner, forge = self.context_runner()
        initial = runner.build_task()
        forge.records.extend([dict(author="adm", body="後續補充-788"),
                              dict(author="outsider", body="外部留言-788")])
        runner.ctx.update(round=1, head="a" * 40, pr=12)
        review = runner.review_task("tester", 12)
        self.assertNotIn("後續補充-788", initial)
        self.assertTrue("後續補充-788" in review, "新階段缺少可信補充")
        self.assertNotIn("外部留言-788", review)

    def test_offline_context(self):
        runner, forge = self.context_runner()
        runner.build_task()
        forge.offline = True
        runner.ctx.update(round=1, head="a" * 40, pr=12)
        review = runner.review_task("tester", 12)
        self.assertTrue("本機目標-788" in review and "首次補充-788" in review, "離線缺少上次需求")

    def test_relaunch_keeps_polled_tasks(self):
        import test_lead_run as fixture

        running = (5, {"status": "running", "agent_status": "working"})
        for stage in ("builder", "review-spec"):
            with self.subTest(stage=stage):
                _, forge = self.context_runner()
                drive = fixture.FakeDrive()
                drive.on("builder", fixture.ok(fixture.GOOD_BUILD))
                for axis in ("spec", "standards"):
                    drive.on(f"review-{axis}", fixture.ok(fixture.finding(axis)))
                drive.on("tester", fixture.ok(fixture.finding("tester")))
                drive.on(stage, running)
                for extra in ("後續補充-788", "再次補充-788"):
                    runner, _, _ = fixture.make(str(self.box / stage), io=forge, drive=drive)
                    with self.assertRaises(lead_run.Waiting):
                        runner.verify(7)
                    forge.records.append(dict(author="adm", body=extra))
                waiting = next(tasks for name, tasks in drive.tasks.items() if stage in name)
                self.assertGreater(len(waiting), 1)
                self.assertTrue("首次補充-788" in waiting[0], "重跑前缺少首次補充")
                for name, tasks in drive.tasks.items():
                    self.assertEqual(len(set(tasks)), 1, f"{name} 的任務在重跑後改變")

    def test_relaunch_offline_reuses_saved_issue(self):
        import test_lead_run as fixture

        body = fixture.GOOD_ISSUE.replace("做 demo", "本機目標-788")

        @issue_views
        def forge(cmd, env=None, stdin=None):
            if self.online and cmd[1:3] == ["issue", "view"]:
                fields = cmd[cmd.index("--json") + 1]
                if fields == "body":
                    return 0, body
                if fields == "comments":
                    return 0, json.dumps([dict(author="adm", body="首次補充-788", url="")])
            return self.gh(cmd, env, stdin)

        def launch():
            runner, _, _ = fixture.make(str(self.box), box=str(self.box), repo="org/repo")
            runner.io = lead_io.LeadIO("org/repo", "lead", run=forge, box=str(self.box), sleep=self.waits.append)
            return runner

        self.online = True
        launch().build_task()
        self.online = False
        runner = launch()
        runner.ctx.update(round=1, head="a" * 40, pr=12)
        try:
            review = runner.review_task("tester", 12)
        except lead_io.GhError as exc:
            self.fail(f"離線重跑中止：{exc}")
        self.assertTrue("本機目標-788" in review and "首次補充-788" in review, "離線重跑缺少上次需求")

    def test_later_rounds_refresh_supplements(self):
        runner, forge = self.context_runner()
        runner.build_task()
        runner.ctx.update(round=1, head="a" * 40, pr=12)
        first = runner.review_task("spec", 12)
        forge.records.append(dict(author="adm", body="後續補充-788"))
        self.assertNotIn("後續補充-788", first)
        fix = runner.build_task("請修正")
        self.assertTrue("後續補充-788" in fix, "退回修正缺少可信補充")
        forge.records.append(dict(author="adm", body="再次補充-788"))
        runner.ctx.update(round=2, head="b" * 40)
        second = runner.review_task("spec", 12)
        self.assertTrue("後續補充-788" in second and "再次補充-788" in second, "第 2 輪審查缺少可信補充")
