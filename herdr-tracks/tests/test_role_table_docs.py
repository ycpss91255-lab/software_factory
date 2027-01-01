import re
import unittest
from pathlib import Path


REFS = Path(__file__).resolve().parents[2] / "skills/tdd-workflow/references"
ROLES = (
    "coordinator", "派工 sub agent", "lead", "寫測試的 tester", "builder",
    "驗收 tester", "Spec reviewer", "Standards reviewer", "最後把關", "researcher",
)
DISPATCH_READ = re.compile(
    r"^[^不禁]*"
    r"讀(?:取)?[^。；]*內文[^。；]*留言"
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
            allowed = [part for part in re.split(r"[。；]", policy)
                       if "派工" in part and DISPATCH_READ.search(part)]
            self.assertTrue(allowed, f"未列明派工時可讀取內文與留言：{policy}")

    def test_coordinator_limits_match_r58_on_pr_diff_and_issue_body(self):
        lines = (REFS / "enforcement-map.md").read_text(encoding="utf-8").splitlines()
        rules = [cells(line)[1] for line in lines if re.match(r"^\|\s*R58\s*\|", line)]
        self.assertEqual(len(rules), 1)
        self.assertRegex(rules[0], r"(?:不|禁止)[^。；]*PR diff")
        header, rows = role_table()
        self.assertIn("不可以做什麼", header)
        limits = [row[header.index("不可以做什麼")] for row in rows if "coordinator" in row[0]]
        self.assertEqual(len(limits), 1)
        self.assertIn("PR diff", limits[0])
        for policy in (rules[0], limits[0]):
            for part in re.split(r"[。；，]", policy):
                if "內文" in part:
                    self.assertIn("派工", part, f"提到內文的子句須列明派工條件：{policy}")

    def test_each_role_names_who_takes_out_of_scope_work(self):
        header, rows = role_table()
        self.assertIn("範圍外的事交給誰", header)
        self.assertTrue(rows)
        recipients = ("使用者", "admin", "主 session", "coordinator", "lead", "tester",
                      "builder", "reviewer", "最後把關", "researcher")
        for row in rows:
            with self.subTest(role=row[0]):
                target = row[header.index("範圍外的事交給誰")]
                self.assertTrue(any(name in target for name in recipients), target)

    def test_r58_cites_the_coordinator_row_of_the_role_table(self):
        lines = (REFS / "enforcement-map.md").read_text(encoding="utf-8").splitlines()
        anchors = [cells(line)[2] for line in lines if re.match(r"^\|\s*R58\s*\|", line)]
        self.assertEqual(len(anchors), 1)
        quotes = re.findall(r"`rules\.md`「([^「」]+)」", anchors[0])
        self.assertTrue(quotes, f"R58 的錨點未引用 rules.md 的角色表：{anchors[0]}")
        _, rows = role_table()
        coordinator = [" | ".join(row) for row in rows if "coordinator" in row[0]]
        self.assertEqual(len(coordinator), 1)
        self.assertTrue(any(quote in coordinator[0] for quote in quotes), quotes)
