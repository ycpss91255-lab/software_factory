import unittest

import _paths  # noqa: F401
import forge_state
import session_message
from test_session_message import CMT, FakeIO


class SessionRecord(unittest.TestCase):
    def test_new_and_legacy_messages_identify_the_escalation(self):
        io = FakeIO()
        kind = "needs-info"
        session_message.compose(kind, 7, "main", "main", io, text="請補驗收條件")
        body = io.log[0][2]
        legacy = ("lead 訊息（2026-01-02）：needs-info\n\n"
                  "收件者：main（session message 只帶本留言連結）\n\n請補驗收條件\n")
        for version, message in (("legacy", legacy), ("current", body)):
            with self.subTest(version=version):
                comment = {"body": message, "author": {"login": "lead"}, "url": CMT}
                snapshot = {"comments": [comment], "labels": [{"name": kind}]}
                result = forge_state.classify(snapshot, 7, {"lead"})
                self.assertEqual((result["kind"], result["handoff_url"]), (kind, CMT))
        self.assertTrue(body.startswith("結論："), body)
        self.assertIn(io.issue_url(7), body)
