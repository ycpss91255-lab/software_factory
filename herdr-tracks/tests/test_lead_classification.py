import json
from pathlib import Path

import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens


class ClassifiedScreens(ScriptedScreens):
    def __init__(self, stops, *, change=None, decisions=None, launch=1):
        super().__init__([reason for kind, reason in stops], [launch] * len(stops))
        self.kinds = [kind for kind, reason in stops]
        self.change = change
        self.decisions = decisions
        self.final = []

    def drive(self, argv):
        if "review-final" in argv[argv.index("--name") + 1]:
            path = Path(argv[argv.index("--task-file") + 1])
            self.final.append(path.read_text(encoding="utf-8"))
        rc, raw = super().drive(argv)
        data = json.loads(raw)
        result = data.get("result", {})
        if result.get("status") == "stalled":
            result["reason_code"] = "format"
            kind = self.kinds.pop(0)
            if kind is None:
                result.pop("needs_decision", None)
            else:
                result["needs_decision"] = kind
        return rc, json.dumps(data)

    def gh(self, args, env):
        raw = super().gh(args, env)
        if args[:2] != ["issue", "view"]:
            return raw
        issue = json.loads(raw)
        if self.change and "stop" in self.events:
            issue["body"] = issue["body"].replace(*self.change)
        if "lead" in self.events and self.decisions is not None:
            issue["comments"] = [dict(author=dict(login="lead-acct"), body=body) for body in self.decisions]
        return json.dumps(issue)


class ClassificationTest(ScriptedCase):
    def test_stop_routes_by_field_independent_of_wording(self):
        for kind in ("none", "seam", "scope", "acceptance", "permission", "irreversible", "rule", None, "other"):
            for reason in ("新增 Test seam", "變更驗收標準"):
                with self.subTest(kind=kind, reason=reason):
                    self.screen = ClassifiedScreens([(kind, reason)])
                    rc, result = self.cli(_paths.tmpdir())
                    self.assertEqual(rc, 2, result)
                    expected = ["stop", "lead"] if kind in ("none", "seam") else ["stop"]
                    self.assertEqual(self.screen.events, expected, result)
