import json
from pathlib import Path

from test_lead_restart import ScriptedCase


class AutoCase(ScriptedCase):
    provide_weekly = False

    def setUp(self):
        self.tmp = self.start([])
        self.root = Path(self.tmp, "p_ws", ".herdr-tracks")
        settings = self.root / "settings"
        settings.mkdir(parents=True, exist_ok=True)
        priority = dict(coding=["codex", "agy"], code_review=["codex", "agy", "claude"],
                        final_review=["claude"], test_writers=["codex", "claude"])
        policy = dict(priority=priority, reserve=dict(codex=10, agy=15, claude=5))
        (settings / "role_switch.json").write_text(json.dumps(dict(key="role_switch", value=policy)))
        self.calls = []
        self.answer = self.screen.drive
        self.screen.drive = self.drive
        self.update(9)

    def update(self, remaining, agy=True, login=True, claude=80):
        data = {name: dict(remaining=value, logged_in=name != "agy" or login,
                           approval=name != "agy" or agy)
                for name, value in dict(codex=remaining, agy=70, claude=claude).items()}
        (self.root / "weekly-quota.json").write_text(json.dumps(data))

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        self.calls.append((name.split("-", 2)[2], argv[argv.index("--kind") + 1]))
        return self.answer(argv)


class AutoRolesTest(AutoCase):
    def test_reset_applies_after_current_round(self):
        answer = self.answer

        def reset(argv):
            result = answer(argv)
            self.update(95)
            return result

        self.answer = reset
        self.completed(self.tmp)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["agy"])
        self.assertIn(("review-spec", "codex"), self.calls)
        self.assertIn(("review-standards", "codex"), self.calls)
        self.assertEqual(self.calls.count(("review-final", "claude")), 1)

    def test_running_builder_finishes_before_fallback(self):
        self.update(90)
        self.screen.prompts["builder"] = ["git status"]
        answer = self.answer

        def drop(argv):
            result = answer(argv)
            self.update(10, agy=False)
            return result

        self.answer = drop
        self.completed(self.tmp)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex", "codex"])
        self.assertIn(("review-spec", "claude"), self.calls)
        self.assertIn(("review-standards", "claude"), self.calls)
