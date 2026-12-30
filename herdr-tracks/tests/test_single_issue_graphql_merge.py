import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict


class GraphqlMergeTest(unittest.TestCase):
    def test_merge_without_lead_denied_for_literal_and_variable_query(self):
        query = 'mutation { mergePullRequest(input: {pullRequestId: "x"}) { clientMutationId } }'
        api = f"{TOKEN}gh api graphql -f"
        commands = (f"{api} query='{query}'", f"q='{query}'; {api} query=\"$q\"")
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            for agy in (False, True):
                for command in commands:
                    with self.subTest(agy=agy, command=command):
                        denied, reason = verdict(command, cwd, agy, pull([7]))
                        self.assertTrue(denied, reason)

    def test_queue_and_auto_merge_point_to_lead(self):
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            for name in ("enqueuePullRequest", "enablePullRequestAutoMerge"):
                query = f'mutation {{ {name}(input: {{pullRequestId: "x"}}) {{ clientMutationId }} }}'
                for agy in (False, True):
                    with self.subTest(agy=agy, name=name):
                        got, reason = verdict(f"{TOKEN}gh api graphql -f query='{query}'", cwd, agy, pull([7]))
                        self.assertTrue(got)
                        self.assertIn("lead", reason.lower())
