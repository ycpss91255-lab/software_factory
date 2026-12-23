import json
import re
import unittest

import _paths  # noqa: F401
import coordinator
import decisions
import lead
from test_coordinator_decide import FakeIO as DecideIO
from test_decisions import dec
from test_generated_escalations import CASES
from test_lead import OK, FakeIO

DATE = "2026-12-05"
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

    def test_decision_evidence_is_the_given_basis(self):
        def decide(link):
            io = DecideIO()
            coordinator.decide(io, "issue", 7, "approve", link, "通過", date=DATE)
            return io.posted[0][2]

        def forwarded(link):
            try:
                return decisions.forwarded_comment("owner", "通過", DATE, link)
            except TypeError as error:
                self.fail(f"轉述決定不接受來源連結：{error}")

        makers = {
            "decide": decide,
            "owner": lambda link: decisions.decision_comment("owner", "approve", link, "通過", DATE),
            "coordinator": lambda link: decisions.coordinator_comment("approve", link, "通過", DATE),
            "supervisor": lambda link: decisions.format_comment(dec(), DATE, basis=link),
            "forwarded": forwarded,
        }
        for source, make in makers.items():
            for link in ("https://alpha.example/o/a/issues/7#issuecomment-1", "https://beta.example/o/b/pull/12"):
                with self.subTest(source=source, link=link):
                    body = make(link)
                    self.assertTrue(body.startswith("結論："), body)
                    self.assertRegex(body, rf"(?m)^依據：.*{re.escape(link)}")
                    self.assertEqual(tokens(body), {link})

    def test_decide_links_a_basis_without_fixed_evidence(self):
        for target, basis, cited in (("issue", "依 #7", 7), ("issue", "依 #9", 9), ("pr", "依 #9", 9),
                                     ("issue", "依 rules.md:8", 7)):
            with self.subTest(target=target, basis=basis):
                io = DecideIO()
                coordinator.decide(io, target, 7, "approve", basis, "通過", date=DATE)
                body = io.posted[0][2]
                self.assertTrue(basis in body, body)
                self.assertEqual(set(URL.findall(body)), {f"https://github.com/o/r/issues/{cited}"})


if __name__ == "__main__":
    unittest.main()
