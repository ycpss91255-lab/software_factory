import json
import unittest

import test_init_delegated_upgrade as fixtures


class AcceptedDifferences(unittest.TestCase):
    relative = ".claude/settings.json"

    def setUp(self):
        case = fixtures.DelegatedUpgrade("run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.cli = case.cli
        self.settings = case.root / self.relative
        self.version = case.root / ".herdr-tracks/app/VERSION"

    def remove_event(self, event):
        data = json.loads(self.settings.read_text())
        data["hooks"].pop(event)
        self.settings.write_text(json.dumps(data))
        return self.settings.read_bytes()

    def test_combined_consent_keeps_settings_and_installs_other_files(self):
        self.case.complete_settings()
        original = self.remove_event("Stop")
        args = ("--apply", "--grant-upgrade")
        before = self.case.state()
        preview = self.cli(*args, agent=False, terminal=True, answers="no\n", success=False)
        self.assertEqual(self.case.state(), before)
        self.assertIn(self.relative, preview)
        self.assertIn("coordinator_stop.py", preview)
        result = self.cli(*args, agent=False, terminal=True)
        self.assertIn(self.relative, result)
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual(self.version.read_text().strip(), "1.1.0")
        self.case.release("1.2.0")
        self.cli("--delegated-upgrade")
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual(self.version.read_text().strip(), "1.2.0")
