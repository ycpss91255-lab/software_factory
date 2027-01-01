import ast
import re
import unittest
from pathlib import Path


class EscalationInventoryTest(unittest.TestCase):
    def test_local_stop_codes_have_owners_and_reasons(self):
        root = Path(__file__).resolve().parents[2]
        source = (root / "herdr-tracks/use/lead_run.py").read_text(encoding="utf-8")
        document = (root / "skills/tdd-workflow/references/escalation.md").read_text(encoding="utf-8")
        codes = []
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "self._local_stop":
                code = node.args[0] if node.args else next(k.value for k in node.keywords if k.arg == "code")
                codes.append(ast.literal_eval(code))
        rows = re.findall(
            r"^\|[ \t]*`?(?:\w+:)?self\._local_stop:(\w+)`?[ \t]*\|[ \t]*(?:lead|coordinator)[ \t]*\|[ \t]*[^|\s][^|\n]*\|",
            document, re.MULTILINE)
        self.assertTrue(codes)
        self.assertCountEqual(codes, rows)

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
