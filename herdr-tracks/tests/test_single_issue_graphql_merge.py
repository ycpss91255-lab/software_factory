import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict


class GraphqlMergeTest(unittest.TestCase):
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
