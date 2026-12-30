from pathlib import Path
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import single_issue_hook
from single_issue_hook import TOKEN, verdict

ENTRY = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"


class GraphqlBodyTest(unittest.TestCase):
    def test_create_and_update_with_two_issues_refused(self):
        with tempfile.TemporaryDirectory() as cwd, mock.patch.object(single_issue_hook, "HOOK", ENTRY):
            for name in ("createPullRequest", "updatePullRequest"):
                query = f'mutation {{ {name}(input: {{body: "Closes #7 Closes #8"}}) {{ clientMutationId }} }}'
                for agy in (False, True):
                    with self.subTest(agy=agy, name=name):
                        denied, reason = verdict(f"{TOKEN}gh api graphql -f query='{query}'", cwd, agy)
                        self.assertTrue(denied, reason)
                        self.assertIn("每個 issue 各開一個 PR", reason)
