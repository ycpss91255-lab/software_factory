import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout

from test_session_message import BASE_CFG, CMT, _paths, session_message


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
    def verify(self, message, recipient="main", forge=None):
        cfg = os.path.join(_paths.tmpdir(), "config.toml")
        with open(cfg, "w", encoding="utf-8") as config:
            config.write(BASE_CFG % '[coordinator]\nname="main"\n')
        stderr = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
            try:
                return session_message.main(
                    ["verify", "--config", cfg, "--to", recipient, "--message", message],
                    io=forge if forge is not None else ForgeRead(),
                )
            except SystemExit as exc:
                self.fail(f"verify 未回傳驗證結果（CLI 結束碼 {exc.code}）\n{stderr.getvalue()}")

    def test_accepts_verified_escalation(self):
        self.assertEqual(self.verify(f"needs-info #7 {CMT}"), 0)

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
