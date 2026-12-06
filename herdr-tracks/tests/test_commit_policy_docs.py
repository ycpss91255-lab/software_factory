"""文件與政策同步（#303）：rules.md、boundaries.md、lead.md、gates.md 改寫 builder 的 commit 方式（commit_tdd.py，
訊息檔在 <ws>/.box、先過 commit_lint），並寫明 sed -i／perl -i、改寫 worktree 檔案與輸出到 /tmp 被拒絕、改用 apply_patch 與 <ws>/.box。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def section(text, title):
    start = text.index(title)
    nxt = text.find("\n## ", start + len(title))
    return text[start:nxt if nxt >= 0 else len(text)]


class CommitDocsTest(unittest.TestCase):
    def test_rules_gives_commit_script(self):
        rules = read("references", "rules.md")
        self.assertIn("commit_tdd.py --worktree <worktree> --message-file <ws>/.box/", rules)

    def test_boundaries_commit_section_uses_script(self):
        sec = section(read("references", "boundaries.md"), "## commit 的方式")
        self.assertNotIn("只用單純的 `git add <paths>` 與 `git commit`", sec)
        for needle in ("commit_tdd.py", "<ws>/.box", "commit_lint", "--amend", "git add", "git -c user", ".box", "批次"):
            self.assertIn(needle, sec, needle)

    def test_boundaries_lists_new_denies(self):
        b = read("references", "boundaries.md")
        for needle in ("sed -i", "perl -i", "apply_patch", "/tmp", "tee", "<ws>/.box"):
            self.assertIn(needle, b, needle)
        row = next(ln for ln in b.splitlines() if ln.startswith("| 改動 git |"))
        self.assertIn("commit_tdd.py", row)

    def test_lead_doc_mentions_script_and_box(self):
        lead = read("references", "lead.md")
        self.assertIn("commit_tdd.py", lead)
        self.assertIn("--add-dir <ws>/.box", lead)
        self.assertIn("sed -i", lead)

    def test_gates_doc_mentions_script(self):
        self.assertIn("commit_tdd.py", read("references", "gates.md"))


if __name__ == "__main__":
    unittest.main()
