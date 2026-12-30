from pathlib import Path
import tempfile
import unittest

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict


class GraphqlSourceTest(unittest.TestCase):
    def test_merge_query_from_file_refused(self):
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            Path(cwd, "merge.graphql").write_text(
                'mutation { mergePullRequest(input: {pullRequestId: "x"}) { clientMutationId } }')
            for field in ("-F query=@merge.graphql", '-f query="$(cat merge.graphql)"'):
                for agy in (False, True):
                    with self.subTest(agy=agy, field=field):
                        denied, reason = verdict(f"{TOKEN}gh api graphql {field}", cwd, agy, pull([7]))
                        self.assertTrue(denied, reason)
                        self.assertIn("每個 issue 各開一個 PR", reason)
