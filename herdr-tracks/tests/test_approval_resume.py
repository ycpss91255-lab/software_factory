import json
from unittest import mock

from test_approve_in_process import ApprovalCase, Screens


class Timeline(Screens):
    def __init__(self, commands):
        super().__init__({"builder": commands})
        self.now = 1000

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        pending = self.prompts["builder"]
        event = pending[0] if pending else None
        rc, out = super().drive(argv)
        if rc != 3:
            return rc, out
        data = json.loads(out)
        if isinstance(event, tuple):
            work_seconds, screen = event
            self.now += work_seconds
            data.update(reason="unknown", screen=screen)
        elif isinstance(event, int):
            self.now += event
            data.update(reason="unknown", screen="正在處理")
        else:
            data["screen"] = f"第 {self.polls} 次執行\n" + data["screen"]
        next(a for a in self.agents if a["name"] == name)["screen"] = data["screen"]
        return rc, json.dumps(data)


class ResumeTest(ApprovalCase):
    def run_events(self, events):
        tmp = self.scenario({})
        self.screen = Timeline(events)
        with mock.patch("time.time", lambda: self.screen.now):
            return self.cli(tmp)[0]

    def check_approvals(self, count):
        self.assertEqual([key for _, key in self.screen.keys if key != "esc"], ["y"] * count)
        entries = [json.loads(line) for line in self.audit.read_text().splitlines()]
        self.assertEqual([(e["action"], e["target"]) for e in entries],
                         [("approved", "git status")] * count)

    def test_unknown_recovers_before_deadline(self):
        self.assertEqual(self.run_events(["git status", 0, 89]), 0)
        self.check_approvals(1)

    def test_work_between_unknown_screens_does_not_consume_grace(self):
        rc = self.run_events(["git status", 0, (300, "已完成建置，正在整理結果")])
        self.check_approvals(1)
        self.assertEqual(rc, 0)

    def test_unknown_reaches_deadline_in_one_run(self):
        self.assertEqual(self.run_events(["git status"] + [0] * 91), 2)
        self.assertEqual(self.screen.waited, 90)
        self.check_approvals(1)

    def changing_screens(self, count):
        tmp = self.scenario({"builder": ["git status"]})
        drive = self.screen.drive
        screens = iter(range(count))

        def poll(argv):
            name = argv[argv.index("--name") + 1]
            if name.endswith("-builder") and self.screen.keys:
                index = next(screens, None)
                if index is not None:
                    screen = f"等待中 {index}"
                    next(a for a in self.screen.agents if a["name"] == name)["screen"] = screen
                    return 3, json.dumps(dict(status="blocked", reason="unknown", screen=screen))
            return drive(argv)

        self.screen.drive = poll
        with mock.patch("time.time", return_value=1000):
            rc = self.cli(tmp)[0]
        self.check_approvals(1)
        return rc

    def test_changing_unknown_screens_reach_wait_limit(self):
        self.assertEqual(self.changing_screens(91), 2)

    def test_changing_unknown_screens_recover_before_wait_limit(self):
        self.assertEqual(self.changing_screens(89), 0)

    def changing_screens_per_approval(self, first, second):
        tmp = self.scenario({"builder": ["git status", "git diff"]})
        drive = self.screen.drive
        segments = {1: [f"等待中 {i}" for i in range(first)],
                    2: [f"整理中 {i}" for i in range(second)]}

        def poll(argv):
            name = argv[argv.index("--name") + 1]
            screens = segments.get(len(self.screen.keys))
            if name.endswith("-builder") and screens:
                screen = screens.pop(0)
                next(a for a in self.screen.agents if a["name"] == name)["screen"] = screen
                return 3, json.dumps(dict(status="blocked", reason="unknown", screen=screen))
            return drive(argv)

        self.screen.drive = poll
        with mock.patch("time.time", return_value=1000):
            rc = self.cli(tmp)[0]
        self.assertEqual([key for _, key in self.screen.keys], ["y", "y"])
        entries = [json.loads(line) for line in self.audit.read_text().splitlines()]
        self.assertEqual([(e["action"], e["target"]) for e in entries],
                         [("approved", "git status"), ("approved", "git diff")])
        return rc

    def test_new_approval_restarts_wait_for_changing_screens(self):
        self.assertEqual(self.changing_screens_per_approval(60, 60), 0)

    def test_changing_screens_reach_wait_limit_after_second_approval(self):
        self.assertEqual(self.changing_screens_per_approval(60, 91), 2)

    def test_unknown_then_denied_command(self):
        rc = self.run_events(["git status", 0, "git status", "git push origin HEAD"])
        self.assertEqual(rc, 0)
        self.assertTrue(self.screen.reviewed)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", key) for key in ("y", "y", "esc")])
        entries = [json.loads(line) for line in self.audit.read_text().splitlines()]
        self.assertEqual([(e["action"], e["target"]) for e in entries],
                         [("approved", "git status")] * 2 + [("rejected", "git push origin HEAD")])

    def test_changed_screen_allows_same_command_again(self):
        self.assertEqual(self.run_events(["git status"] * 2), 0)
        self.check_approvals(2)

    def test_consecutive_approvals_are_bounded(self):
        rc = self.run_events(["git status"] * 20)
        count = len(self.screen.keys)
        self.assertGreaterEqual(count, 2)
        self.assertLess(count, 20)
        self.assertIn(rc, (2, 4))
        self.check_approvals(count)

    def test_delayed_clear_finishes_with_one_key(self):
        tmp = self.scenario({"builder": ["git status"] * 2})
        drive = self.screen.drive

        def delayed(argv):
            rc, out = drive(argv)
            if rc == 3 and self.screen.keys:
                name = argv[argv.index("--name") + 1]
                next(a for a in self.screen.agents if a["name"] == name)["screen"] = "已核准"
            return rc, out

        self.screen.drive = delayed
        self.assertEqual(self.cli(tmp)[0], 0)
        self.check_approvals(1)
