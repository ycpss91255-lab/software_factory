import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
from test_cleanup_team_close import FakeEnv  # noqa: E402


class ListFailEnv(FakeEnv):
    def __init__(self, tmp, fail_agent_list_from=1, pr_state="CLOSED"):
        super().__init__(tmp, pr_state=pr_state)
        self.fail_from, self.agent_lists = fail_agent_list_from, 0

    def __call__(self, cmd, env=None, timeout=120, stdout_only=False):
        if cmd[0] == "herdr" and cmd[1:3] == ["agent", "list"]:
            self.agent_lists += 1
            if self.agent_lists >= self.fail_from:
                self.calls.append(list(cmd))
                return 124, "逾時（120 秒）：herdr"
        return super().__call__(cmd, env, timeout, stdout_only)


class HerdrListFailureTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = self._t.name

    def test_agent_list_failing_before_planning_closes_no_tab_and_fails(self):
        env = ListFailEnv(self.tmp, fail_agent_list_from=1)
        rc, _ = env.main("--closed-unmerged", "--phase", "agents")
        self.assertNotEqual(rc, 0)
        self.assertIn("i7", env.labels())
        self.assertEqual(env.names(), ["i7-claude-lead", "i7-codex-builder"])
        self.assertFalse([c for c in env.calls if c[:3] in (["herdr", "tab", "close"], ["herdr", "pane", "close"])])

    def test_agent_list_failing_after_closing_is_not_reported_as_no_residual(self):
        env = ListFailEnv(self.tmp, fail_agent_list_from=2)
        rc, out = env.main("--closed-unmerged", "--phase", "agents")
        self.assertNotEqual(rc, 0)
        self.assertNotEqual(json.loads(out).get("residual"), [])

    def test_rest_phase_comment_does_not_claim_no_residual_when_listing_fails(self):
        env = ListFailEnv(self.tmp, fail_agent_list_from=2)
        cm = os.path.join(self.tmp, "c.md")
        env.main("--closed-unmerged", "--comment-out", cm)
        self.assertNotIn("無殘留", open(cm, encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
