import json

from test_lead_auto_roles import AutoCase


class RunningTest(AutoCase):
    def kinds(self, wanted):
        return {kind for role, kind in self.calls if role == wanted}

    def test_rerun_keeps_unfinished_builder(self):
        self.update(90)
        answer = self.answer

        def running(argv):
            if len(self.calls) > 1:
                raise KeyboardInterrupt
            name = argv[argv.index("--name") + 1]
            self.screen.add_agent(name, self.screen.add_tab(name)[1])
            self.update(9)
            return 5, json.dumps(dict(status="running", agent_status="working"))

        self.answer = running
        self.interrupted(self.tmp)
        self.assertEqual(self.calls, [("builder", "codex")] * 2)
        self.answer = answer
        self.completed(self.tmp)
        self.assertEqual(self.kinds("builder"), {"codex"})
        self.assertEqual(self.kinds("review-spec"), {"agy"})

    def test_rerun_keeps_finished_stages(self):
        self.update(90)
        answer = self.answer

        def interrupt(argv):
            if argv[argv.index("--name") + 1].endswith("-tester"):
                raise KeyboardInterrupt
            return answer(argv)

        self.answer = interrupt
        self.interrupted(self.tmp)
        self.assertEqual(self.kinds("review-spec"), {"codex"})
        self.answer = answer
        self.update(9, claude=0)
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"]["acceptance"] = ["codex", "agy", "claude"]
        policy["value"]["priority"]["final_review"] = ["claude", "agy"]
        settings.write_text(json.dumps(policy))
        self.calls.clear()
        self.completed(self.tmp)
        self.assertLessEqual(self.kinds("builder"), {"codex"})
        self.assertLessEqual(self.kinds("review-spec"), {"codex"})
        self.assertEqual(self.kinds("tester"), {"agy"})
        self.assertEqual(self.kinds("review-final"), {"agy"})
