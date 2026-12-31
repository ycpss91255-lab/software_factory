import json

import _paths
from test_lead_classification import ClassifiedScreens
from test_lead_restart import ScriptedCase


class RewritingScreens(ClassifiedScreens):
    def gh(self, args, env):
        raw = super().gh(args, env)
        if args[:2] != ["issue", "view"] or "lead" not in self.events:
            return raw
        issue = json.loads(raw)
        issue["body"] = issue["body"].replace("demo 可用", "只需啟動")
        return json.dumps(issue)


class OriginalAcceptanceTest(ScriptedCase):
    def test_acceptance_rewritten_by_lead_stops_or_reaches_final_with_original(self):
        body = ("結論：續派。\nneeds_decision: none\n依據：https://example.test/7\n\n"
                "[decision:lead-0123456789abcdef]")
        self.screen = RewritingScreens([("none", "補件")], decisions=[body], launch=0)
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(self.screen.events[:2], ["stop", "lead"], result)
        if rc != 2:
            self.assertEqual(rc, 0, result)
            self.assertEqual(len(self.screen.final), 1)
            self.assertTrue("- [ ] demo 可用" in self.screen.final[0], "最後把關看不到原驗收標準")
