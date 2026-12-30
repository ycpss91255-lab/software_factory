import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from test_lead_io import issue_views
from test_session_message import BASE_CFG, CMT, FakeIO, _paths, session_message
from test_ws_code_names import configure_code
import lead_io


class ForgeRead:
    def __init__(self, author="lead-acct", label="needs-info", comment_url=CMT):
        self.author = author
        self.label = label
        self.comment_url = comment_url

    def issue_comment_records(self, issue):
        if issue == 7:
            return [{"author": self.author, "url": self.comment_url, "body": "請補充驗收條件"}]
        return []

    def labels(self, issue):
        return [self.label] if issue == 7 else []

    def has_label(self, issue, label):
        return label in self.labels(issue)


class VerifyTest(unittest.TestCase):
    def test_unlisted_reports_redirect_to_issue_comments(self):
        cfg = os.path.join(_paths.tmpdir(), "config.toml")
        with open(cfg, "w", encoding="utf-8") as config:
            config.write(BASE_CFG % '[coordinator]\nname="main"\n')
        for kind, content in (("cross-issue", ["--text", "已收到"]),
                              ("cross-issue", ["--comment-url", CMT]),
                              ("progress", ["--text", "測試進行中"])):
            with self.subTest(kind=kind, content=content):
                forge = FakeIO()
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    try:
                        rc = session_message.main(["--config", cfg, "--issue", "7", "--to", "main",
                                                   "--type", kind, *content], io=forge)
                    except SystemExit as exc:
                        rc = exc.code
                self.assertNotEqual(rc, 0)
                self.assertEqual(forge.log, [])
                self.assertNotIn(f"{kind} #7 ", out.getvalue())
                self.assertIn("留言", out.getvalue() + err.getvalue())

    def test_decision_request_text_is_recorded_and_verified(self):
        cfg = os.path.join(_paths.tmpdir(), "config.toml")
        with open(cfg, "w", encoding="utf-8") as config:
            config.write(BASE_CFG % '[coordinator]\nname="main"\n')
        forge = FakeIO()
        with redirect_stdout(io.StringIO()) as out:
            rc = session_message.main(["--config", cfg, "--issue", "7", "--to", "main", "--type", "needs-decision",
                                       "--text", "發布前請核准：選 A 或 B"], io=forge)
        self.assertEqual(rc, 0, out.getvalue())
        payload, line = out.getvalue().splitlines()
        self.assertEqual(line, f"needs-decision #7 {CMT}")
        self.assertEqual(json.loads(payload), {"to": "main", "message": line})
        comments = [entry for entry in forge.log if entry[0] == "comment"]
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0][1], 7)
        self.assertIn("發布前請核准：選 A 或 B", comments[0][2])
        self.assertIn(("label", 7, "needs-decision"), forge.log)
        self.assertEqual(self.verify(line, forge=ForgeRead(label="needs-decision")), 0)

    def test_verify_rejects_cross_issue_to_coordinator(self):
        self.assertEqual(self.verify(f"cross-issue #7 {CMT}", recipient="main"), 1)

    def test_workspace_recipients_round_trip_with_old_config_name(self):
        ws = _paths.tmpdir()
        configure_code(ws, "sf")
        cfg = os.path.join(ws, "config.toml")
        with open(cfg, "w", encoding="utf-8") as config:
            config.write(BASE_CFG % '[coordinator]\nname="main"\n')
        for kind, recipient in (("needs-info", "sf-coordinator"), ("cross-issue", "sf-i9-lead")):
            with self.subTest(kind=kind):
                with redirect_stdout(io.StringIO()) as buf:
                    rc = session_message.main(["--config", cfg, "--issue", "7", "--type", kind,
                                               "--to", recipient, "--comment-url", CMT])
                self.assertEqual(rc, 0, buf.getvalue())
                payload, line = buf.getvalue().splitlines()
                self.assertEqual(json.loads(payload), {"to": recipient, "message": line})
                self.assertEqual(line, f"{kind} #7 {CMT}")
                for target in (recipient.replace("sf-", "base-"), "main", recipient):
                    with self.subTest(target=target), redirect_stdout(io.StringIO()) as result:
                        rc = session_message.main(["verify", "--config", cfg, "--to", target,
                                                   "--message", line], io=ForgeRead())
                        data = json.loads(result.getvalue())
                        if target == recipient:
                            self.assertEqual(rc, 0, data)
                            self.assertEqual(data, {"type": kind, "issue": 7, "comment_url": CMT})
                        else:
                            self.assertEqual(rc, 1, data)
                            self.assertIn("error", data)

    def verify(self, message, recipient="main", forge=None, *, real_reader=False):
        cfg = os.path.join(_paths.tmpdir(), "config.toml")
        with open(cfg, "w", encoding="utf-8") as config:
            config.write(BASE_CFG % '[coordinator]\nname="main"\n')
        stderr = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
            try:
                return session_message.main(
                    ["verify", "--config", cfg, "--to", recipient, "--message", message],
                    io=None if real_reader else (forge if forge is not None else ForgeRead()),
                )
            except SystemExit as exc:
                self.fail(f"verify 未回傳驗證結果（CLI 結束碼 {exc.code}）\n{stderr.getvalue()}")

    def test_accepts_verified_escalation(self):
        self.assertEqual(self.verify(f"needs-info #7 {CMT}"), 0)

    def test_accepts_verified_escalation_through_forge_reader(self):
        def run(command, env):
            if command[:4] == ["gh", "auth", "token", "--user"]:
                return 0, command[4]
            if command == ["gh", "api", "user", "--jq", ".login"]:
                return 0, env["GH_TOKEN"]
            if command[:4] == ["gh", "issue", "view", "7"] and "-R" in command:
                self.assertEqual(command[command.index("-R") + 1], "o/r")
                fields = command[command.index("--json") + 1]
                if fields == "comments":
                    body = "請補充驗收條件"
                    if "--jq" not in command:
                        return 0, json.dumps({"comments": [
                            {"author": {"login": "lead-acct"}, "body": body, "url": CMT},
                        ]})
                    projection = command[command.index("--jq") + 1]
                    record = {"author": "lead-acct", "body": body}
                    if ".url" in projection:
                        record["url"] = CMT
                    return 0, json.dumps([record])
                if fields == "labels":
                    return 0, json.dumps(["needs-info"])
                if fields == "body":
                    return 0, "內文"
            self.fail(f"非預期的 forge 命令：{command!r}")

        with patch.object(lead_io, "_default_run", side_effect=issue_views(run)):
            self.assertEqual(self.verify(f"needs-info #7 {CMT}", real_reader=True), 0)

    def test_rejects_malformed_line(self):
        self.assertEqual(self.verify(f"請處理 needs-info #7 {CMT}"), 1)

    def test_rejects_unknown_type(self):
        self.assertEqual(self.verify(f"done #7 {CMT}"), 1)

    def test_rejects_foreign_comment(self):
        self.assertEqual(self.verify(f"needs-info #7 {CMT.replace('/issues/7', '/issues/8')}"), 1)

    def test_rejects_unlisted_comment(self):
        self.assertEqual(self.verify(f"needs-info #7 {CMT}", forge=ForgeRead(comment_url=CMT.replace("123", "124"))), 1)

    def test_rejects_non_lead_author(self):
        self.assertEqual(self.verify(f"needs-info #7 {CMT}", forge=ForgeRead(author="bld")), 1)

    def test_rejects_wrong_label(self):
        self.assertEqual(self.verify(f"needs-info #7 {CMT}", forge=ForgeRead(label="needs-decision")), 1)

    def test_rejects_invalid_recipient(self):
        self.assertEqual(self.verify(f"needs-info #7 {CMT}", recipient="i8-claude-lead"), 1)

    def test_accepts_every_escalation_type_matching_label(self):
        for kind in ("needs-coordinator", "needs-decision", "needs-info", "ready-for-human"):
            with self.subTest(kind=kind):
                self.assertEqual(self.verify(f"{kind} #7 {CMT}", forge=ForgeRead(label=kind)), 0)

    def test_accepts_cross_issue_to_other_lead(self):
        forge = ForgeRead(label="in-progress")
        self.assertEqual(self.verify(f"cross-issue #7 {CMT}", recipient="i9-claude-lead", forge=forge), 0)

    def test_rejects_recipient_outside_coordinator_and_leads(self):
        for recipient in ("i9-codex-builder", "user", "other-main"):
            with self.subTest(recipient=recipient):
                self.assertEqual(self.verify(f"cross-issue #7 {CMT}", recipient=recipient), 1)

    def test_rejects_cross_issue_to_sender_own_lead(self):
        self.assertEqual(self.verify(f"cross-issue #7 {CMT}", recipient="i7-claude-lead"), 1)

    def test_rejection_writes_nothing_to_forge(self):
        forge = RecordingForge(author="bld")
        self.assertEqual(self.verify(f"needs-info #7 {CMT}", forge=forge), 1)
        self.assertEqual(forge.writes, [])


class RecordingForge(ForgeRead):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.writes = []

    def comment(self, issue, body):
        self.writes.append(("comment", issue, body))
        return CMT

    def add_label(self, issue, label):
        self.writes.append(("label", issue, label))

    def remove_label(self, issue, label):
        self.writes.append(("unlabel", issue, label))
