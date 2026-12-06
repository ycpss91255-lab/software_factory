import json
import os
import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402
from test_red_by_tester_chain import CHAIN  # noqa: E402
from test_lead_run import make  # noqa: E402
from test_tester_approvals import EDIT_SCREEN  # noqa: E402

AGENT = "i7-codex-test-writer"
HASH = "0123456789abcdef"


class TestWriterCommandPolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()
        self.ctx = {"worktree": "/w/p_ws/worktree/7/demo", "box": "/w/p_ws/.box", "ws": "/w/p_ws"}

    def decide(self, cmd):
        return policy.decide_command(self.pol, "test_writer", cmd, self.ctx, cwd=self.ctx["worktree"])[0]

    def test_test_writer_is_a_policy_role(self):
        self.assertIn("test_writer", policy.ROLES)

    def test_test_writer_may_stage_and_commit_through_commit_tdd(self):
        self.assertEqual(self.decide("git add tests/test_a.py"), "allow")
        self.assertEqual(self.decide("python3 -I herdr-tracks/use/commit_tdd.py --worktree /w/p_ws/worktree/7/demo "
                                     "--message-file /w/p_ws/.box/i7-commit-msg.txt"), "allow")

    def test_test_writer_may_not_push_merge_or_message_the_coordinator(self):
        for cmd in ("python3 -I herdr-tracks/use/push_branch.py --config c.toml --worktree /w/p_ws/worktree/7/demo",
                    "gh pr merge 12 --merge", "gh issue create --title x",
                    "python3 -I herdr-tracks/use/session_message.py --to coord"):
            self.assertEqual(self.decide(cmd), "deny", cmd)

    def test_lead_hands_the_test_writer_role_to_approvals(self):
        tmp = _paths.tmpdir()
        r, _, _ = make(tmp, resolved=CHAIN)
        cmd = r.approve_cmd(AGENT, "codex", "test_writer")
        self.assertIn("--role test_writer", cmd)
        self.assertIn("--cwd " + r.wt_path, cmd)


class TestWriterEditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "p_ws")
        self.box = os.path.join(self.ws, ".box")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(self.box)
        os.makedirs(os.path.join(self.wt, "tests"))
        with open(os.path.join(self.box, f"{AGENT}.state.json"), "w") as f:
            json.dump({"hash": HASH, "phase": "submitted", "fixes": 0}, f)
        self.audit = os.path.join(self.box, "approvals-7.jsonl")

    def handle(self, dest):
        keys = []

        def herdr(*a):
            if a[:2] == ("agent", "list"):
                return {"result": {"agents": [{"name": AGENT, "pane_id": "p9"}]}}
            if a[:2] == ("pane", "read"):
                return {"raw": EDIT_SCREEN.format(dest=dest)}
            if a[:2] == ("pane", "send-keys"):
                keys.append(a[3])
            return {}
        ctx = {"worktree": self.wt, "box": self.box, "ws": self.ws}
        res = approvals.handle(policy.load(), "test_writer", "codex", AGENT, ctx, self.wt, herdr, self.audit)
        return res["action"], keys

    def test_editing_a_test_file_is_approved(self):
        self.assertEqual(self.handle(os.path.join(self.wt, "tests", "test_a.py")), ("approved", ["y"]))

    def test_editing_an_implementation_file_is_rejected(self):
        self.assertEqual(self.handle(os.path.join(self.wt, "src", "a.py")), ("rejected", ["esc"]))

    def test_own_result_and_commit_message_are_approved(self):
        self.assertEqual(self.handle(os.path.join(self.box, f"{AGENT}.{HASH}.result.json")), ("approved", ["y"]))
        self.assertEqual(self.handle(os.path.join(self.box, "i7-commit-msg.txt")), ("approved", ["y"]))


if __name__ == "__main__":
    unittest.main()
