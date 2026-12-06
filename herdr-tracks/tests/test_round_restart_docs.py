"""每輪 review 重啟的文件（#247）：lead.md、cleanup.md、team-layout.md、rules.md、SKILL.md、coordinator.md 說法一致，
並列出「每輪取代關閉」是整組一次關閉（#233）的例外。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class RoundRestartDocsTest(unittest.TestCase):
    def test_lead_doc_describes_the_per_round_restart_and_its_enforcement(self):
        doc = read("references", "lead.md")
        for needle in ("每輪重啟（#247）", "round_restart", "start_round", "retire", "ensure_slot", "全新 agent", "新 session",
                       "builder 沿用", "-r<輪次>", "lead-<n>.state.json", "rounds", "重啟檢查", "沒有續用", "ready-for-human",
                       "review-round", "輪次與 agent 識別不得與上一輪相同", "不重置", "連續失敗超過上限"):
            self.assertIn(needle, doc, needle)

    def test_lead_doc_matches_what_the_code_does_and_when(self):
        doc = read("references", "lead.md")
        for needle in ("不判斷它新舊", "confirm_fresh", "派工後", "不採用這一輪的結果", "pr=<PR>", "狀態檔遺失", "舊 PR 的標記不算",
                       "不含 CLI 名稱", "herdr 呼叫失敗"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("一律不派工、先重啟", doc)

    def test_lead_doc_no_longer_says_reviewers_return_to_the_same_agent(self):
        doc = read("references", "lead.md")
        self.assertNotIn("reviewer、tester 的後續輪次同樣回到原本的 agent", doc)
        self.assertNotIn("`lead_run.py` 自己不啟動也不關閉任何 agent", doc)
        self.assertIn("`-review-spec`、`-review-standards`、`-tester`", doc)
        self.assertIn("第 2 輪起", doc)

    def test_cleanup_doc_lists_the_per_round_replacement_as_the_exception(self):
        doc = read("references", "cleanup.md")
        for needle in ("每輪取代關閉", "例外", "#247", "不做階段性關閉", "輪次、agent 名稱、關閉結果", "先關閉並驗證", "round_restart"):
            self.assertIn(needle, doc, needle)
        self.assertNotIn("reviewer 與 tester 的後續輪次同樣回到原本的 agent", doc)

    def test_lead_and_cleanup_agree_on_the_exception(self):
        for name in ("lead.md", "cleanup.md", "coordinator.md"):
            doc = read("references", name)
            self.assertIn("每輪取代關閉", doc, name)
            self.assertIn("#247", doc, name)

    def test_team_layout_doc_restarts_by_retire_then_ensure_only(self):
        doc = read("references", "team-layout.md")
        self.assertNotIn("也可以直接在同一個 pane 重新 start", doc)
        for needle in ("retire", "ensure_slot", "round_restart", "-r<輪次>", "位置表順序不變", "每輪重啟（#247）", "關不掉"):
            self.assertIn(needle, doc, needle)

    def test_rules_doc_says_every_round_is_a_fresh_reviewer_and_tester(self):
        doc = read("references", "rules.md")
        for needle in ("每一輪", "全新 agent", "builder 沿用", "#247", "round_restart"):
            self.assertIn(needle, doc, needle)

    def test_skill_index_mentions_the_per_round_restart(self):
        doc = read("SKILL.md")
        for needle in ("每輪重啟", "#247", "全新 agent", "builder 沿用"):
            self.assertIn(needle, doc, needle)


if __name__ == "__main__":
    unittest.main()
