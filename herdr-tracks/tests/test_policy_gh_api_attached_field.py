import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "
ROLES = ("coordinator", "lead", "builder", "tester", "test_writer", "reviewer", "researcher", "supervisor")
ADD = "mutation{addComment(input:{subjectId:\"I_x\",body:\"hi\"}){clientMutationId}}"
SAMPLE = f"gh api graphql -fquery='{ADD}'"
ATTACHED = [
    SAMPLE,
    f"gh api graphql -Fquery='{ADD}'",
    f"gh api graphql -fQUERY='{ADD.upper()}'",
    f"gh api graphql -FQuery='{ADD}'",
    f"gh api graphql -f'query={ADD}'",
    f"gh api graphql -f\"query={ADD}\"",
    f"gh api graphql '-fquery={ADD}'",
    f"gh api graphql \"-Fquery={ADD}\"",
    f"gh api graphql -ifquery='{ADD}'",
    f"gh   api   graphql   -fquery='{ADD}'",
    f"gh api graphql\t-fquery='{ADD}'",
    f"/usr/bin/gh api graphql -fquery='{ADD}'",
    f"gh -R o/r api graphql -fquery='{ADD}'",
    f"gh api -X POST graphql -fquery='{ADD}'",
    f"gh api graphql --raw-field=query='{ADD}'",
    f"gh api graphql --field=query='{ADD}'",
    f"gh api graphql --raw-field query='{ADD}'",
    f"gh api graphql -F query='{ADD}'",
    f"gh api repos/o/r/issues/5/comments -fbody='hi'",
]
READ_ONLY = [
    "gh api repos/o/r/pulls --jq '.[] | .title'",
    "gh api repos/o/r/pulls -q '.[].title'",
    "gh api repos/o/r/pulls -H 'Accept: application/json' --paginate",
    "gh api -i repos/o/r/pulls",
]


class GhApiAttachedFieldTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role):
        return policy.decide_command(self.pol, role, TOK + cmd, CTX, CTX["worktree"])

    def test_attached_field_mutation_sample_denied_as_read_only_rule(self):
        v, why = self.d(SAMPLE, "builder")
        self.assertEqual(v, "deny")
        self.assertIn("唯讀", why)

    def test_attached_field_variants_denied_for_every_agent_role(self):
        for role in ROLES:
            for cmd in ATTACHED:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_read_only_gh_api_without_fields_still_allowed(self):
        for role in ROLES:
            for cmd in READ_ONLY:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "allow")


if __name__ == "__main__":
    unittest.main()
