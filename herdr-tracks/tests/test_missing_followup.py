import json
import unittest

import _paths  # noqa: F401
import lead
from test_lead import FakeIO
from test_review_evidence import BASE_SHA, bug, run


class FollowupTest(unittest.TestCase):
    def test_only_unlinked_findings_need_followup(self):
        base = dict(reproduces=True, command="python3 -I x.py", output="KeyError", sha=BASE_SHA)
        linked = dict(bug(base=base, file="known.py"), issue="後續 issue #123 已追蹤")
        missing = bug(base=base, file="lost.py")
        for findings in ([linked, missing], [linked], [missing]):
            with self.subTest(files=[item["file"] for item in findings]):
                io = FakeIO([run(findings)])
                lead.run_issue(7, io)
                body = io.comments[-1]
                block = json.loads(body.split("```json")[-1].split("```")[0])
                self.assertEqual(block["status"], "ok")
                if missing in findings:
                    self.assertIn("lost.py", body)
                    self.assertNotIn("2 項", block["next"])
                    self.assertRegex(block["next"], r"1\s*項.*issue|lost\.py")
                else:
                    self.assertNotIn("開後續 issue", block["next"])

    def test_citing_a_rule_issue_is_not_a_followup(self):
        base = dict(reproduces=True, command="python3 -I x.py", output="KeyError", sha=BASE_SHA)
        linked = dict(bug(base=base, file="known.py"), issue="後續 issue #123 已追蹤")
        cited = dict(bug(base=base, file="cited.py"), issue="違反 #415 的註解規則")
        io = FakeIO([run([linked, cited])])
        lead.run_issue(7, io)
        body = io.comments[-1]
        block = json.loads(body.split("```json")[-1].split("```")[0])
        self.assertEqual(block["status"], "ok")
        self.assertRegex(body, r"(?m)^.*缺.*cited\.py")
        self.assertNotRegex(body, r"(?m)^.*缺.*known\.py")
        self.assertRegex(block["next"], r"1\s*項.*issue|cited\.py")
        self.assertNotIn("known.py", block["next"])
