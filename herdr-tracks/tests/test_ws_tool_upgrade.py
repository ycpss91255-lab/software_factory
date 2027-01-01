import unittest

import test_init_delegated_upgrade as upgrades


class ToolUpgrade(unittest.TestCase):
    def test_upgrade_preserves_registered_tool(self):
        fixture = upgrades.DelegatedUpgrade()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        path = "tools/remote_test.sh"
        (fixture.root / "tools").mkdir()
        (fixture.root / path).write_text("echo ok\n")
        fixture.cli("--register-tool", path, "--interpreter", "bash", "--role", "lead",
                    terminal=True, agent=False)
        self.assertIn(path, fixture.cli("--list-tools", terminal=True, agent=False))
        fixture.cli("--only", "ws-harness", "--apply", "--yes", agent=False)
        self.assertIn(path, fixture.cli("--list-tools", terminal=True, agent=False))
