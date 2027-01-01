import json
from pathlib import Path

from test_lead_restart import ScriptedCase
from test_lead_run import ok
from test_red_by_tester_chain import WROTE


class DefaultFallbackTest(ScriptedCase):
    def setUp(self):
        self.tmp = self.start([])
        self.root = Path(self.tmp, "p_ws", ".herdr-tracks")
        self.root.mkdir(parents=True, exist_ok=True)
        self.calls = []
        self.answer = self.screen.drive
        self.screen.drive = self.drive

    def quota(self, codex, claude, agy):
        stats = {name: dict(remaining=value, logged_in=True, approval=True)
                 for name, value in dict(codex=codex, claude=claude, agy=agy).items()}
        (self.root / "weekly-quota.json").write_text(json.dumps(stats))

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        role = name.split("-", 2)[2]
        self.calls.append((role, argv[argv.index("--kind") + 1]))
        if role.startswith("test-writer"):
            return 0, json.dumps(ok(WROTE)[1])
        return self.answer(argv)

    def test_only_one_vendor_supplies_one_writer_then_builder(self):
        self.quota(0, 0, 91)
        self.screen.script.append(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        self.assertEqual(self.calls, [("test-writer", "agy"), ("builder", "agy")])

    def test_only_vendor_completes_all_review_stages(self):
        self.quota(0, 0, 91)
        self.completed(self.tmp)
        self.assertCountEqual(self.calls, [(role, "agy") for role in (
            "builder", "review-spec", "review-standards", "tester", "review-final")])
        self.assertEqual(self.calls[-1], ("review-final", "agy"))
