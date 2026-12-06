import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401,E402
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import coordinator  # noqa: E402
import handoff  # noqa: E402
import lead  # noqa: E402
import policy  # noqa: E402
import pr_gates  # noqa: E402
from test_coordinator import FakeHerdr  # noqa: E402
from test_lead import BAD, OK, FakeIO  # noqa: E402

WS = "/w/demo_ws"
WT = f"{WS}/worktree/7/demo"
CTX = {"worktree": WT, "box": f"{WS}/.box", "ws": WS}
TOK = "GH_TOKEN=$(gh auth token --user a) "


class FlowScenarioTest(unittest.TestCase):
    def test_dispatch_deny_legal_entry_accept_merge_wrapup(self):
        pol = policy.load()

        h = FakeHerdr()
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, h, cwd=f"{WS}/src", box=box)
        flat = [" ".join(c) for c in h.calls]
        self.assertTrue(any("agent start i7-claude-lead" in c for c in flat), flat)
        self.assertTrue(any(c.startswith("agent prompt i7-claude-lead") and "#7" in c for c in flat), flat)

        for role in ("lead", "builder"):
            verdict, why = policy.decide_command(pol, role, TOK + "gh pr merge 12 --merge", CTX, WT)
            self.assertEqual(verdict, "deny", role)
            self.assertIn("lead_run", why)

        with mock.patch.object(coordinator, "HERE", "/s/herdr-tracks/use"):
            cmd = coordinator.lead_run_command("/c/config.toml", 7, "demo", WS, f"{WS}/src")
        self.assertIn("lead_run.py", cmd)
        self.assertEqual(policy.decide_command(pol, "lead", cmd, CTX, WT)[0], "allow")

        io = FakeIO([BAD, OK])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "done", res)
        order = [x if isinstance(x, str) else x[0] for x in io.log]
        want = ["verify", "fix", "verify", "merge", "cleanup", "comment"]
        it = iter(order)
        self.assertTrue(all(step in it for step in want), order)

        final = io.comments[-1]
        self.assertEqual(handoff.check_comment(final), [])
        gate = pr_gates.gate_handoff({"comments": [{"body": final}]}, dict(pr_gates.DEFAULTS, require_handoff=True))
        self.assertEqual(gate["status"], "pass", gate)


if __name__ == "__main__":
    unittest.main()
