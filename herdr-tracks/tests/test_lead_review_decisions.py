import _paths
from test_lead_classification import ClassifiedScreens
from test_lead_restart import ScriptedCase


class StopTest(ScriptedCase):
    def test_final_launch_includes_all_decisions_and_original_acceptance(self):
        decisions = [
            f"結論：{text}\nneeds_decision: {kind}\n依據：https://example.test/7\n\n[decision:lead-{i:016x}]"
            for i, (text, kind) in enumerate([("取消 demo 可用條件甲", "none"), ("補測介面乙", "seam")])
        ]
        self.screen = ClassifiedScreens([("none", "補件")], decisions=decisions, launch=0)
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(rc, 0, result)
        self.assertEqual(len(self.screen.final), 1)
        task = self.screen.final[0]
        for expected in ("取消 demo 可用條件甲", "補測介面乙", "- [ ] demo 可用"):
            with self.subTest(expected=expected):
                self.assertTrue(expected in task, f"最後把關啟動任務缺少 {expected}")
        instructions = task.split("你是 PR #", 1)[-1].split("【本機附錄", 1)[0]
        self.assertTrue(any("驗收標準" in section and "none" in section and "退回" in section
                            for section in instructions.split("\n\n")), "未要求退回誤標 none 的驗收標準變更")
