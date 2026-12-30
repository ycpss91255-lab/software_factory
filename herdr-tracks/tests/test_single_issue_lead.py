import json
import unittest

import _paths
import lead_run
import test_lead_run as fixture
from test_pr_read_all import Pull


def lead_guard(base, refs, body=fixture.GOOD_BODY):
    pr = Pull(1)
    read = pr.gh
    runner, _, _ = fixture.make(_paths.tmpdir(), base=base)
    statuses = runner.io.gh

    def gh(*args):
        if args[:2] == ("repo", "view"):
            jq = "--jq" in args or "-q" in args
            return "agent\n" if jq else json.dumps({"defaultBranchRef": {"name": "agent"}})
        if any("/statuses" in str(arg) for arg in args):
            return statuses(*args)
        reply = read(*args)
        if args[:2] != ("pr", "view"):
            return reply
        info = dict(json.loads(reply), body=body, baseRefName=base, headRefName="fix/7-demo",
                    closingIssuesReferences=[{"number": n} for n in refs])
        fields = args[args.index("--json") + 1].split(",")
        return json.dumps({key: info[key] for key in fields if key in info})

    pr.gh = runner.io.gh = gh
    runner.snapshot = lambda number: lead_run.fetch_snapshot(runner.io, "o/r", number)
    return runner.merge_guard(7, {"pr": 12, "head_sha": pr.head})


class LeadTest(unittest.TestCase):
    def test_exactly_one_issue_can_merge(self):
        self.assertIsNone(lead_guard("agent", [7]))

    def test_other_counts_refused(self):
        for refs in ([7, 8], []):
            with self.subTest(refs=refs):
                self.assertIn("每個 issue 各開一個 PR", lead_guard("agent", refs) or "")
