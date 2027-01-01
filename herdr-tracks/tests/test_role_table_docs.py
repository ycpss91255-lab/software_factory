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
