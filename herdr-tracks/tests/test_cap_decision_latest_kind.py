from test_cap_decision import BUILDER, CapScenario, decisions
from test_red_by_tester_chain import names


LATER = "上一輪沒有推送任何修改，請依原驗收條件處理。"


class LatestKindCapTest(CapScenario):
    def test_new_untyped_decision_does_not_inherit_the_earlier_return(self):
        self.reach_cap()
        first = names(self.run_lead())
        self.assertEqual(first[-1:], [BUILDER], first)
        self.io.comment(7, decisions.forwarded_comment("coordinator", LATER, "2026-12-20", "https://example.org/issues/7"))
        self.assertEqual(names(self.run_lead()), [])
