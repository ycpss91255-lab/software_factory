"""label 詞彙的強制點（#237）：全 repo 不得再出現舊標籤、對應表單一來源、文件同步。
舊標籤字串在此用拼接，避免本檔自己命中掃描。"""
import os
import re
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
REPO = os.path.join(ROOT, "..")
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import report  # noqa: E402

OLD = "needs-" + "owner"
# 唯一允許提到舊標籤的檔案：程式的相容常數、文件的相容說明
ALLOWED = {os.path.join("herdr-tracks", "use", "report.py"),
           os.path.join(".agents", "skills", "tdd-workflow", "references", "escalation.md")}
SKIP_DIRS = {".git", "__pycache__", "node_modules"}


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def repo_files():
    for d, dirs, files in os.walk(REPO):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            yield os.path.join(d, f)


class NoLegacyLabelTest(unittest.TestCase):
    def test_legacy_label_appears_only_in_the_allowed_files(self):
        hits = []
        for p in repo_files():
            rel = os.path.relpath(p, REPO)
            try:
                with open(p, encoding="utf-8") as f:
                    text = f.read()
            except (UnicodeDecodeError, OSError):
                continue
            if OLD in text and rel not in ALLOWED:
                hits.append(rel)
        self.assertEqual(hits, [], "程式、測試、文件不得再出現舊標籤（相容說明只能在 report.py 與 escalation.md）")

    def test_the_constant_in_report_is_the_legacy_label(self):
        self.assertEqual(report.LEGACY_LABELS, (OLD,))

    def test_the_legacy_label_is_documented_as_read_as_needs_decision(self):
        text = read("..", ".agents", "skills", "tdd-workflow", "references", "escalation.md")
        self.assertIn(OLD, text)
        self.assertRegex(text, r"舊.{0,40}視為 `needs-decision`")


class EscalationTableTest(unittest.TestCase):
    def table(self):
        rows = {}
        for line in read("..", ".agents", "skills", "tdd-workflow", "references", "escalation.md").splitlines():
            m = re.match(r"^\|\s*`(\w+)`\s*\|\s*`([a-z-]+)`\s*\|", line)
            if m:
                rows[m.group(1)] = m.group(2)
        return rows

    def test_the_doc_table_is_the_code_table(self):
        self.assertEqual(self.table(), report.REASON_LABELS)

    def test_the_doc_states_the_one_status_label_rule_and_triage_removal(self):
        text = read("..", ".agents", "skills", "tdd-workflow", "references", "escalation.md")
        self.assertIn("同一 issue 只留一個狀態標籤", text)
        self.assertIn("needs-triage", text)
        self.assertIn("LeadIO.add_label", text)

    def test_the_doc_explains_creating_the_missing_labels(self):
        text = read("..", ".agents", "skills", "tdd-workflow", "references", "escalation.md")
        self.assertIn("label_sync.py", text)
        self.assertIn("只新增", text)
        self.assertIn("--force", text)


class DocsSyncTest(unittest.TestCase):
    def test_lead_coordinator_and_readme_name_the_three_labels(self):
        for parts in (("..", ".agents", "skills", "tdd-workflow", "references", "lead.md"), ("..", ".agents", "skills", "tdd-workflow", "references", "coordinator.md"), ("README.md",)):
            text = read(*parts)
            for label in report.ESCALATION_LABELS:
                self.assertIn(label, text, f"{'/'.join(parts)} 缺少 {label}")

    def test_lead_and_coordinator_point_to_the_escalation_table(self):
        for name in ("lead.md", "coordinator.md"):
            self.assertIn("escalation.md", read("..", ".agents", "skills", "tdd-workflow", "references", name))


if __name__ == "__main__":
    unittest.main()
