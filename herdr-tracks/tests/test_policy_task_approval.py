from pathlib import Path
import unittest

import _paths
import test_codex_role_policy as fixtures
from test_lead_run import make


class TaskApprovalTest(unittest.TestCase):
    def test_verified_policy_removes_blanket_escalation_for_writers(self):
        runner, _, _ = make(_paths.tmpdir())
        ws = Path(runner.ws)
        hooks, _ = fixtures.RolePolicyTest().register_hook(ws)
        config = ws / "config.toml"
        config.write_text('[codex.approval]\nbuilder="policy"\ntest_writer="policy"\n')
        runner.config = str(config)
        for role in ("coding", "test_writer"):
            with self.subTest(role=role):
                text = runner.commit_approval(role, "codex")
                self.assertNotIn("都要直接申請核准", text)
                self.assertNotIn("索引刻意設為唯讀", text)
        hooks.unlink()
        for role in ("coding", "test_writer"):
            text = runner.commit_approval(role, "codex")
            self.assertIn("核准", text)
            self.assertIn("commit_tdd.py", text)
