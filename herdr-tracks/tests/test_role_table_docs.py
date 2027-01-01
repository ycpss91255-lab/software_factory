import re
import unittest
from pathlib import Path


REFS = Path(__file__).resolve().parents[2] / "skills/tdd-workflow/references"
ROLES = (
    "coordinator", "派工 sub agent", "lead", "寫測試的 tester", "builder",
    "驗收 tester", "Spec reviewer", "Standards reviewer", "最後把關", "researcher",
)


def cells(line):
    return [value.strip() for value in line.strip().strip("|").split("|")]


def role_table():
    lines = (REFS / "rules.md").read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^\|\s*角色\s*\|", line):
            rows = []
            for row in lines[index + 2:]:
                if not row.startswith("|"):
                    break
                rows.append(cells(row))
            return cells(line), rows
    raise AssertionError("rules.md 缺少角色表")


class RoleTableTest(unittest.TestCase):
    def test_each_role_has_responsibilities_permissions_limits_and_handoff(self):
        header, rows = role_table()
        fields = ("負責什麼", "可以做什麼", "不可以做什麼", "範圍外的事交給誰")
        self.assertFalse(set(fields) - set(header), header)
        for role in ROLES:
            with self.subTest(role=role):
                matches = [row for row in rows if row[0] == role or
                           (role == "coordinator" and row[0] == "主 session（coordinator）")]
                self.assertEqual(len(matches), 1)
                row = matches[0]
                self.assertEqual(len(row), len(header))
                for field in fields:
                    self.assertNotIn(row[header.index(field)], ("", "-", "—"), field)

    def test_r58_and_coordinator_allow_reading_issue_and_comments_for_dispatch(self):
        lines = (REFS / "enforcement-map.md").read_text(encoding="utf-8").splitlines()
        rules = [cells(line)[1] for line in lines if re.match(r"^\|\s*R58\s*\|", line)]
        self.assertEqual(len(rules), 1)
        header, rows = role_table()
        coordinator = [row for row in rows if "coordinator" in row[0]]
        self.assertEqual(len(coordinator), 1)
        for policy in (rules[0], coordinator[0][header.index("可以做什麼")]
                       if "可以做什麼" in header else ""):
            self.assertIn("派工", policy)
            self.assertRegex(policy, r"(?<!不)(?<!禁)(?<!不得)讀(?:取)?[^。；]*內文[^。；]*留言")
