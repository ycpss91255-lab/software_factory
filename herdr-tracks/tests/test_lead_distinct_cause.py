import json

import _paths
from test_lead_restart import BEHIND, FORMAT, ScriptedCase, ScriptedScreens


class CodedScreens(ScriptedScreens):
    def __init__(self, steps):
        super().__init__([message for code, message in steps])
        self.codes = [code for code, message in steps]

    def drive(self, argv):
        rc, raw = super().drive(argv)
        data = json.loads(raw)
        if data.get("result", {}).get("status") == "stalled":
            data["result"]["reason_code"] = self.codes.pop(0)
        return rc, json.dumps(data)


class DecisionScreens(CodedScreens):
    def __init__(self, decision, cause):
        super().__init__([("denied_stuck", cause)])
        self.decision = decision
        self.lead_prompts = []

    def gh(self, args, env):
        out = super().gh(args, env)
        if args[:2] == ["issue", "view"]:
            body = f"決定：{self.decision}\n類型：approve\n\n[decision:coordinator-0123456789]"
            comment = dict(author=dict(login="lead-acct"), body=body)
            issue = json.loads(out)
            issue["comments"].insert(0, comment)
            return json.dumps(issue)
        return out

    def run(self, argv, **kw):
        if argv[:2] == ["claude", "-p"]:
            self.lead_prompts.append(argv[2])
        return super().run(argv, **kw)


class ReviewerScreens(CodedScreens):
    def __init__(self, steps):
        super().__init__(steps)
        self.prompts = {"review-spec": ["git status"] * 400}

    def run(self, argv, **kw):
        if argv[:2] == ["claude", "-p"] and self.events.count("lead") == 3:
            self.prompts = {}
        return super().run(argv, **kw)


class LeadDistinctCauseTest(ScriptedCase):
    def test_denied_builder_passes_existing_decision_and_cause_to_lead(self):
        decision = "維持原分支並繼續實作"
        cause = "推送工作分支再次被拒絕"
        self.screen = DecisionScreens(decision, cause)
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["stop", "lead"], result)
        prompt, = self.screen.lead_prompts
        self.assertIn(decision, prompt)
        self.assertIn(cause, prompt)
        self.assertEqual(rc, 0, result)

    def test_denied_again_with_existing_decision_escalates_with_builder_cause(self):
        cause = "推送工作分支再次被拒絕"
        self.screen = DecisionScreens("維持原分支並繼續實作", cause)
        self.screen.script.append(cause)
        self.screen.codes.append("denied_stuck")
        self.escalated(_paths.tmpdir())
        self.assertIn(cause, "\n".join(self.screen.comments))
        self.assertEqual(self.screen.events, ["stop", "lead", "stop"])

    def test_each_distinct_cause_gets_its_own_lead(self):
        tmp = _paths.tmpdir()
        self.screen = CodedScreens([("format", FORMAT), ("branch_behind", "前次交接完成，" + BEHIND)])
        rc, result = self.cli(tmp)
        self.assertEqual(self.screen.events, ["stop", "lead", "stop", "lead"], result)
        self.assertEqual(rc, 0, result)
        self.assertTrue(self.screen.reviewed)

    def test_same_code_ignores_background_and_missing_code_defaults_to_stalled(self):
        for code in ("branch_behind", None):
            with self.subTest(code=code):
                messages = ["前次交接完成，" + BEHIND, BEHIND]
                if code:
                    tmp = _paths.tmpdir()
                    self.screen = CodedScreens([(code, msg) for msg in messages])
                else:
                    tmp = self.start(messages)
                self.escalated(tmp)
                self.assertEqual(self.screen.events, ["stop", "lead", "stop"])

    def test_fourth_distinct_code_in_one_step_escalates(self):
        self.screen = CodedScreens([(code, "交接完成後停下") for code in
                                    ("format", "branch_behind", "approval_stuck", "denied_stuck")])
        self.escalated(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["stop", "lead"] * 3 + ["stop"])

    def test_other_step_still_gets_a_lead_after_three_in_the_builder_step(self):
        self.screen = ReviewerScreens([(code, "交接完成後停下") for code in
                                       ("format", "branch_behind", "denied_stuck")])
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["stop", "lead"] * 3 + ["lead"], result)
        self.assertEqual(rc, 0, result)
        self.assertTrue(self.screen.reviewed)
