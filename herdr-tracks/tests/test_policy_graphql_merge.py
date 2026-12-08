import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "
ROLES = ("coordinator", "lead", "builder", "tester", "test_writer", "reviewer", "researcher", "supervisor")
ENQUEUE = "mutation { enqueuePullRequest(input: {pullRequestId: \"PR_x\"}) { mergeQueueEntry { id } } }"
INLINE = [
    f"gh api graphql -f query='{ENQUEUE}'",
    "gh api graphql -f query='mutation{enqueuePullRequest(input:{pullRequestId:\"PR_x\"}){clientMutationId}}'",
    "gh api graphql -f query='mutation { ENQUEUEPULLREQUEST(input: {}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { EnqueuePullRequest(input: {}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { MergePullRequest(input: {}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { enablepullrequestautomerge(input: {}) { clientMutationId } }'",
    "gh   api   graphql   -f   query='mutation { enqueuePullRequest (input: {}) { clientMutationId } }'",
    f"gh api graphql -F query='{ENQUEUE}'",
    f"gh api graphql --raw-field query='{ENQUEUE}'",
    f"gh api graphql --field=query='{ENQUEUE}'",
    f"gh api graphql -fquery='{ENQUEUE}'",
    f"gh api -X POST graphql -f query='{ENQUEUE}'",
    f"gh api --method=POST graphql -f query='{ENQUEUE}'",
    f"gh api -H 'Accept: application/json' graphql -f query='{ENQUEUE}'",
    f"gh api /graphql -f query='{ENQUEUE}'",
    f"gh -R o/r api graphql -f query='{ENQUEUE}'",
    f"/usr/bin/gh api graphql -f query='{ENQUEUE}'",
    "gh api graphql --input - <<< '{\"query\": \"mutation { enqueuePullRequest(input: {}) { clientMutationId } }\"}'",
    "gh api graphql --input=- <<< '{\"query\": \"mutation { mergePullRequest(input: {}) { clientMutationId } }\"}'",
    "gh api graphql -f query='mutation { a: enablePullRequestAutoMerge(input: {}) { clientMutationId } }'",
]
OPAQUE = [
    "gh api graphql --input - <<'EOF'\n{\"query\": \"mutation { enqueuePullRequest(input: {}) { x } }\"}\nEOF",
    "echo '{\"query\": \"mutation { enqueuePullRequest(input: {}) { x } }\"}' | " + TOK + "gh api graphql --input -",
    "gh api graphql --input /w/demo_ws/.box/q.json",
]


class GraphqlMergeMutationTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role):
        return policy.decide_command(self.pol, role, TOK + cmd, CTX, CTX["worktree"])

    def test_inline_merge_mutations_denied_with_merge_reason_for_every_agent_role(self):
        for role in ROLES:
            for cmd in INLINE:
                with self.subTest(role=role, cmd=cmd):
                    v, why = self.d(cmd, role)
                    self.assertEqual(v, "deny")
                    self.assertIn("lead_run", why)
                    self.assertIn("enqueuePullRequest", why)

    def test_query_content_outside_the_command_text_still_denied(self):
        for role in ROLES:
            for cmd in OPAQUE:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_read_only_graphql_and_pr_view_not_reported_as_merge(self):
        for role in ROLES:
            with self.subTest(role=role):
                v, why = self.d("gh api graphql -f query='query { repository(owner: \"o\", name: \"r\") "
                                "{ pullRequest(number: 5) { mergeable } } }'", role)
                self.assertNotIn("lead_run", why)
                self.assertEqual(self.d("gh pr view 5 --json mergeStateStatus", role)[0], "allow")


if __name__ == "__main__":
    unittest.main()
