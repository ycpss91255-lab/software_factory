import ast
import re
import unittest
from pathlib import Path


class LeadInventoryTest(unittest.TestCase):
    def test_each_issue_loop_stop_has_a_documented_owner_and_reason(self):
        root = Path(__file__).resolve().parents[2]
        source = (root / "herdr-tracks/use/lead.py").read_text(encoding="utf-8")
        document = (root / "skills/tdd-workflow/references/escalation.md").read_text(encoding="utf-8")
        stops = []
        for owner in ast.parse(source).body:
            if not isinstance(owner, ast.FunctionDef):
                continue
            for node in ast.walk(owner):
                if isinstance(node, ast.Call) and ast.unparse(node.func) == "_escalate":
                    stops.append(f"lead.py:{owner.name}:_escalate")
                if isinstance(node, ast.Dict) and any(
                        key is not None and ast.unparse(key) == "'action'" and ast.unparse(value) == "'escalate'"
                        for key, value in zip(node.keys, node.values)):
                    stops.append(f"lead.py:{owner.name}:escalate")
        rows = re.findall(
            r"^\|\s*`?(lead\.py:\w+:\w+)`?\s*\|\s*(?:lead|coordinator)\s*\|\s*[^|\s][^|\n]*\|",
            document, re.MULTILINE)
        self.assertTrue(stops)
        self.assertCountEqual(stops, rows)
