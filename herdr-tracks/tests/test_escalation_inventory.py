import ast
import re
import unittest
from pathlib import Path


class EscalationInventoryTest(unittest.TestCase):
    def test_each_stop_has_a_documented_owner_and_reason(self):
        root = Path(__file__).resolve().parents[2]
        source = (root / "herdr-tracks/use/lead_run.py").read_text(encoding="utf-8")
        document = (root / "skills/tdd-workflow/references/escalation.md").read_text(encoding="utf-8")
        tree = ast.parse(source)
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        stops = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            call = ast.unparse(node.func)
            if call == "Waiting" and node.args and ast.unparse(node.args[0]) == "'running'":
                continue
            if call in {"self._stop", "self._hold", "self._hold_tests_wrong", "self._judgment",
                        "lead._escalate", "Waiting", "FetchFailed"}:
                owner = parents[node]
                while not isinstance(owner, ast.FunctionDef):
                    owner = parents[owner]
                stops.append(f"{owner.name}:{call}")
        rows = re.findall(
            r"^\|\s*`?(\w+:[\w.]+)`?\s*\|\s*(?:lead|coordinator)\s*\|\s*[^|\s][^|\n]*\|",
            document, re.MULTILINE)
        self.assertTrue(stops)
        self.assertCountEqual(stops, rows)
