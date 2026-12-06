"""政策矛盾修正的文件同步（#254）：rules.md 與 boundaries.md 的描述要和 policy.default.toml 一致，不再自相矛盾。"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class MergeConsistencyTest(unittest.TestCase):
    def test_no_document_says_lead_or_supervisor_may_run_merge(self):
        for name in ("rules.md", "boundaries.md"):
            doc = read("references", name)
            self.assertNotIn("只有 lead**（supervisor、admin 沿用）", doc, name)
            self.assertNotIn("**只有 lead**", doc, name)

    def test_merge_rule_names_lead_run_and_admin(self):
        rules = read("references", "rules.md")
        sec = rules[rules.index("## 合併規則"):]
        for needle in ("lead_run", "admin", "agent 不自己下 gh pr merge"):
            self.assertIn(needle, sec, needle)
        b = read("references", "boundaries.md")
        row = next(ln for ln in b.splitlines() if ln.startswith("| 合併 |"))
        self.assertIn("lead_run", row)
        self.assertIn("admin", row)

    def test_policy_has_no_allow_merge_for_agent_roles(self):
        toml = read("..", "..", "..", "herdr-tracks", "policy.default.toml")
        m = re.search(r"pattern = '\^gh\\s\+pr\\s\+merge[^\n]*\nroles = (\[[^\]]*\])", toml)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), '["admin"]')


class RolePermissionDocsTest(unittest.TestCase):
    def test_issue_create_close_rules_documented(self):
        rules = read("references", "rules.md")
        b = read("references", "boundaries.md")
        for doc, name in ((rules, "rules.md"), (b, "boundaries.md")):
            for needle in ("gh issue create", "gh pr close", "gh issue close", "triage"):
                self.assertIn(needle, doc, (name, needle))

    def test_agents_do_not_open_issues_statement_matches_policy(self):
        rules = read("references", "rules.md")
        self.assertNotIn("agent 帳號不開 issue", rules)
        self.assertIn("builder", rules[rules.index("開 issue"):][:400])

    def test_issue_team_term_defined(self):
        rules = read("references", "rules.md")
        self.assertIn("issue team", rules)
        self.assertIn("一個 issue 開啟的所有 herdr agent", rules)
        self.assertIn("issue team", read("references", "boundaries.md"))


class HerdrAndRmDocsTest(unittest.TestCase):
    def test_herdr_scope_convention_documented(self):
        b = read("references", "boundaries.md")
        for needle in ("HERDR_TRACKS_ISSUE", "HERDR_TAB_ID", "HERDR_PANE_ID", "[herdr]", "i<n>-"):
            self.assertIn(needle, b, needle)
        row = next(ln for ln in b.splitlines() if ln.startswith("| herdr |"))
        self.assertIn("issue team", row)
        self.assertNotIn("| 全部 |", row)

    def test_rm_rule_documented(self):
        b = read("references", "boundaries.md")
        row = next(ln for ln in b.splitlines() if ln.startswith("| 檔案異動 |"))
        self.assertIn("worktree 根", row)
        self.assertIn(".git", row)
        self.assertIn("git worktree remove", row)

    def test_new_denials_listed_in_forbidden_table(self):
        b = read("references", "boundaries.md")
        forbidden = b[b.index("禁止（附理由"):b.index("## commit 的方式")]
        for needle in ("gh issue create", "gh pr close", "gh issue close", "gh pr merge", "rm"):
            self.assertIn(needle, forbidden, needle)


if __name__ == "__main__":
    unittest.main()
