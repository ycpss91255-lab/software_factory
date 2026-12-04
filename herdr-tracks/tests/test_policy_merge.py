"""合併只允許 lead_run 內部呼叫與 admin（#254）：agent 角色（含 lead、supervisor 的 Bash）一律 deny。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "
AGENT_ROLES = ("coordinator", "lead", "builder", "tester", "reviewer", "researcher", "supervisor")
MERGE = "gh pr merge 5 --merge"
BYPASS = [
    MERGE,
    "gh pr merge 5 --merge --delete-branch",
    "gh pr merge 5",
    "gh pr merge 5 --auto --merge",
    "gh pr merge --merge 5",
    'gh "pr" merge 5 --merge',
    "gh   pr    merge   5   --merge",
    "gh -R o/r pr merge 5 --merge",
    "gh --repo=o/r pr merge 5 --merge",
    "env X=1 gh pr merge 5 --merge",
    "/usr/bin/gh pr merge 5 --merge",
    "bash -c 'gh pr merge 5 --merge'",
    "git status && gh pr merge 5 --merge",
    "gh api -X PUT repos/o/r/pulls/5/merge",
    "gh api repos/o/r/pulls/5/merge --method PUT -f merge_method=merge",
    "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
]


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role, tok=TOK):
        return policy.decide_command(self.pol, role, tok + cmd, CTX, CTX["worktree"])

    def test_every_agent_role_denied_with_lead_run_reason(self):
        for role in AGENT_ROLES:
            v, why = self.d(MERGE, role)
            with self.subTest(role=role):
                self.assertEqual(v, "deny")
                self.assertIn("lead_run", why)

    def test_bypass_forms_denied_for_lead_and_builder(self):
        for role in ("lead", "builder", "supervisor"):
            for cmd in BYPASS:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_admin_merge_commit_allowed(self):
        self.assertEqual(self.d(MERGE, "admin")[0], "allow")
        self.assertEqual(self.d("gh pr merge 5 --merge --delete-branch", "admin")[0], "allow")

    def test_admin_still_cannot_squash_rebase_admin_flag_or_omit_merge(self):
        for cmd in ("gh pr merge 5 --squash", "gh pr merge 5 --rebase", "gh pr merge 5 --admin --merge", "gh pr merge 5"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "admin")[0], "deny")

    def test_lead_run_tool_still_allowed_for_lead(self):
        cmd = "python3 -I herdr-tracks/tools/lead_run.py --issue 5 --config c.toml"
        self.assertEqual(self.d(cmd, "lead")[0], "allow")

    def test_pr_view_and_checks_not_blocked(self):
        for role in AGENT_ROLES:
            for cmd in ("gh pr view 5", "gh pr checks 5", "gh pr list"):
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "allow")


if __name__ == "__main__":
    unittest.main()
