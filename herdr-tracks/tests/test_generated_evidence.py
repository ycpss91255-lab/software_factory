import json
import re
import unittest

import _paths  # noqa: F401
import lead
from test_generated_escalations import CASES
from test_lead import OK, FakeIO

URL = re.compile(r"https?://[^\s<>`()（）「」，。；、]+")
FILE = re.compile(r"`[^`\s:]+:[1-9][0-9]*`")
SHA = re.compile(r"(?<![a-zA-Z0-9_])[0-9a-fA-F]{40}(?![a-zA-Z0-9_])")


def split(body):
    prose, _, rest = body.partition("```json")
    return prose, json.loads(rest.rpartition("```")[0])


def tokens(text):
    return {found for rx in (URL, FILE, SHA) for found in rx.findall(text)}


class ProjectIO(FakeIO):
    def __init__(self, results, project):
        super().__init__(results)
        self.root = f"https://{project}.example/org/{project}"

    def issue_url(self, issue):
        return f"{self.root}/issues/{issue}"

    def known(self, sha=None):
        return {f"{self.root}/issues/7", f"{self.root}/issues/9", f"{self.root}/pull/12"} | ({sha} if sha else set())


class GeneratedEvidence(unittest.TestCase):
    def assert_only_known(self, text, known):
        found = tokens(text)
        self.assertTrue(found, f"沒有證據：{text}")
        self.assertLessEqual(found, known, "證據與本次事件無關")

    def test_closing_evidence_comes_from_this_event(self):
        for project in ("alpha", "beta"):
            for outcome, pr, sha in (("merged", 12, "ab" * 20), ("closed", 12, "abc1234"), ("abandoned", None, None)):
                with self.subTest(project=project, outcome=outcome):
                    io = ProjectIO([], project)
                    lead.close_team(7, io, outcome, pr, sha, False, reason="需求取消")
                    self.assert_only_known(split(io.comments[0])[0], io.known(sha))

    def test_escalation_evidence_comes_from_this_event(self):
        for project in ("alpha", "beta"):
            for name, result in CASES.items():
                with self.subTest(project=project, case=name):
                    io = ProjectIO([result], project)
                    lead.run_issue(7, io)
                    self.assert_only_known(split(io.comments[0])[0], io.known())

    def assert_items_cite_event(self, items, io):
        self.assertTrue(items)
        for item in items:
            self.assert_only_known(item, io.known("ab" * 20))

    def test_escalation_blockers_carry_evidence(self):
        for name, result in CASES.items():
            with self.subTest(case=name):
                io = ProjectIO([result], "alpha")
                lead.run_issue(7, io)
                self.assert_items_cite_event(split(io.comments[0])[1]["blockers"], io)

    def test_merged_decisions_carry_evidence(self):
        io = ProjectIO([{**OK, "decision": {"kind": "merge", "summary": "驗收通過，合併變更"}}], "alpha")
        lead.run_issue(7, io)
        self.assert_items_cite_event(split(io.comments[0])[1]["decisions"], io)


if __name__ == "__main__":
    unittest.main()
