"""PR 關閉後自動整組關閉與放棄 issue 的文件（#243）：cleanup.md、lead.md、coordinator.md、SKILL.md、boundaries.md、pitfalls.md。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class TeamCloseDocsTest(unittest.TestCase):
    def test_cleanup_doc_has_the_automatic_order_the_hook_point_and_the_phases(self):
        doc = read("references", "cleanup.md")
        for needle in ("#243", "issue team", "自動", "PR 關閉未合併", "不再停在 blocked", "register_cleanup_hook", "docker", "#248",
                       "--phase", "agents", "rest", "位置表", "team-<n>.layout.json", "尚無 PR", "--abandon", "ready-for-human",
                       "重跑", "冪等", "命名不符"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("先在 issue 留言記錄放棄與原因，再以同一組工具整組關閉", doc)   # 不再是手動兩步

    def test_lead_doc_replaces_the_blocked_hold_and_describes_abandon(self):
        doc = read("references", "lead.md")
        for needle in ("#243", "整組關閉", "--abandon", "close_team", "尚無 PR", "PR 開著", "已合併", "拒絕", "記錄",
                       "needs-decision", "needs-info", "ready-for-human", "不關閉"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("PR 已關閉但未合併 → 無法續跑，上報 `needs_decision`", doc)
        self.assertIn("--ignore-pr", doc)

    def test_coordinator_doc_explains_who_runs_abandon_and_the_redispatch_change(self):
        doc = read("references", "coordinator.md")
        for needle in ("#243", "--abandon", "lead_run_command", "整組關閉", "同一個分支名", "--ignore-pr", "保留"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("沿用同一個分支名時，lead 會 blocked 並提示", doc)

    def test_skill_index_mentions_automatic_close_and_abandon(self):
        doc = read("SKILL.md")
        for needle in ("#243", "--abandon", "自動"):
            self.assertIn(needle, doc, needle)

    def test_boundaries_and_pitfalls_record_the_policy_and_the_behaviour_change(self):
        b = read("references", "boundaries.md")
        for needle in ("tab close", "pane close", "--abandon", "#243"):
            self.assertIn(needle, b, needle)
        p = read("references", "pitfalls.md")
        for needle in ("#243", "整組關閉", "--ignore-pr"):
            self.assertIn(needle, p, needle)


if __name__ == "__main__":
    unittest.main()
