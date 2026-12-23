import unittest

import _paths  # noqa: F401
import lead
from test_lead import OK, FakeIO

QUESTION = {"kind": "scope_change", "question": "要放寬範圍嗎？",
            "options": [{"name": "維持", "impact": "不變"}], "recommendation": "維持"}
CASES = {
    "blocker": {"blocker": "權限不足"},
    "conflict": {**OK, "conflict": 9},
    "needs_decision": {**OK, "decision": QUESTION},
    "fallback": {"blocker": "寄到 someone" + "@" + "example.com"},
}


class GeneratedEscalations(unittest.TestCase):
    def prose(self, result):
        io = FakeIO([result])
        lead.run_issue(7, io)
        self.assertEqual(len(io.comments), 1)
        text, mark, _ = io.comments[0].partition("```json")
        self.assertTrue(mark)
        return text

    def test_escalation_handoff_opens_with_conclusion_and_has_link(self):
        for name, result in CASES.items():
            text = self.prose(result)
            with self.subTest(case=name, check="conclusion"):
                self.assertTrue(text.startswith("結論："), text)
            with self.subTest(case=name, check="evidence"):
                self.assertRegex(text, r"(?<![\w+.-])https://[\w-]+")


if __name__ == "__main__":
    unittest.main()
