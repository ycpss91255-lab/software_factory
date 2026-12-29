import re
import tempfile
import unittest

import _paths  # noqa: F401
import coordinator
import decisions
import lead
from test_coordinator import FakeHerdr
from test_coordinator_decide import FakeIO
from test_decisions import dec
from test_generated_evidence import tokens
from test_lead import FakeIO as LeadIO


class GeneratedComments(unittest.TestCase):
    def test_decide_links_to_cited_repository(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "return", "依 other/repo#9", "補上測試")
        self.assertEqual(len(io.posted), 1)
        body = io.posted[0][2]
        self.assertIn("https://github.com/other/repo/issues/9", body)
        self.assertNotIn(io.issue_url(9), body)

    def test_decide_excludes_adjacent_chinese_from_owner(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "return", "依據other/repo#9", "補上測試")
        self.assertEqual(len(io.posted), 1)
        body = io.posted[0][2]
        self.assertIn("https://github.com/other/repo/issues/9", body)
        self.assertNotIn("https://github.com/依據other/", body)

    def test_lead_prompt_references_writing_rules(self):
        runner = FakeHerdr()
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, runner, cwd="<workdir>/demo_ws", box=box)
        prompts = [call for call in runner.calls if call[:2] == ["agent", "prompt"]]
        self.assertTrue(prompts)
        self.assertIn("writing.md", " ".join(prompts[0]))

    def test_handoff_evidence_outside_json(self):
        for outcome, pr, sha in (("merged", 12, "ab" * 20), ("closed", 12, "abc1234"), ("abandoned", None, None)):
            io = LeadIO([])
            lead.close_team(7, io, outcome, pr, sha, False, reason="需求取消")
            prose = io.comments[0].partition("```json")[0]
            with self.subTest(outcome=outcome, check="evidence"):
                evidence = r"(?<![\w+.-])https://[\w-]+"
                if sha and len(sha) == 40:
                    evidence += rf"|(?<![a-zA-Z0-9_]){sha}(?![a-zA-Z0-9_])"
                self.assertRegex(prose, evidence)
            with self.subTest(outcome=outcome, check="conclusion"):
                self.assertTrue(prose.startswith("結論："), prose)

    def test_plain_basis_is_refused(self):
        date = "2026-12-05"
        basis = "依範圍規則"
        io = FakeIO()
        for source, make in {
            "decide": lambda: coordinator.decide(io, "issue", 7, "approve", basis, "見 #7", date=date),
            "owner": lambda: decisions.decision_comment("owner", "approve", basis, "見 #7", date),
            "coordinator": lambda: decisions.coordinator_comment("approve", basis, "見 #7", date),
            "supervisor": lambda: decisions.format_comment(dec(), date, basis=basis),
            "forwarded": lambda: decisions.forwarded_comment("owner", "見 #7", date),
        }.items():
            with self.subTest(source=source), self.assertRaises(ValueError):
                make()
        self.assertEqual(io.posted, [])

    def test_forwarded_format_with_source(self):
        link = "https://example.org/issues/7#issuecomment-123"
        body = decisions.forwarded_comment("owner", "通過", "2026-12-05", link)
        self.assertTrue(body.startswith("結論："), body)
        self.assertIn(link, body.partition("```json")[0])

    def test_decision_format_with_evidence(self):
        date = "2026-12-05"
        io = FakeIO()
        link = io.issue_url(7)
        basis = f"依 {link}"
        coordinator.decide(io, "issue", 7, "approve", basis, "通過", date=date)
        bodies = {
            "decide": io.posted[0][2],
            "owner": decisions.decision_comment("owner", "approve", basis, "通過", date),
            "coordinator": decisions.coordinator_comment("approve", basis, "通過", date),
            "supervisor": decisions.format_comment(dec(), date, basis=basis),
        }
        for source, body in bodies.items():
            with self.subTest(source=source, check="conclusion"):
                self.assertTrue(body.startswith("結論："), body.splitlines()[0])
            with self.subTest(source=source, check="evidence"):
                prose = re.sub(r"^\[decision:.*?\]$", "", body, flags=re.M)
                self.assertEqual(tokens(prose.partition("```json")[0]), {link})
