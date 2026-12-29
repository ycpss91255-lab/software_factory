import json
import unittest

import _paths
import lead_run
import test_lead_run as fixture
import test_pr_read_all as base
import test_pr_read_drift as drift
import test_pr_read_merge as merge


class MergeRecheckReport(unittest.TestCase):
    def report(self, pr):
        return merge.MergeRecheck.guard(self, pr) or ""

    def test_merge_page_failure(self):
        for key in ("commits", "files", "comments", "reviews"):
            with self.subTest(collection=key):
                pr = base.Pull()
                if key in ("comments", "reviews"):
                    pr.rows[key] = [dict(body="紀錄", author=dict(login="rev")) for _ in range(107)]
                    pr.totals[key] = 107
                pr.broken = key
                report = self.report(pr)
                self.assertRegex(report, "422|page 2|分頁")
                base.check_report(self, report, key, 100, pr.totals[key], pr.head)

    def test_merge_page_drift(self):
        for change in ("head", "total"):
            with self.subTest(change=change):
                pr = base.Pull()
                read = pr.gh

                def gh(*args):
                    data = read(*args)
                    if "after=cursor100" in args and "commits(" in str(args):
                        reply = json.loads(data)
                        node = reply["data"]["repository"]["pullRequest"]
                        if change == "head":
                            node["headRefOid"] = "c" * 40
                        else:
                            node["commits"]["totalCount"] = 109
                        return json.dumps(reply)
                    return data

                pr.gh = gh
                base.check_report(self, self.report(pr), "commits", 100, 106, pr.head)

    def test_merge_commit_file_limit(self):
        pr = drift.small()
        pr.commit_files[pr.head] = [dict(filename=f"src/{i}.py") for i in range(3000)]
        runner, _, _ = fixture.make(_paths.tmpdir())
        runner.io.gh = lambda *args: "[[]]"
        runner.snapshot = lambda number: lead_run.fetch_snapshot(pr, "o/r", number)
        report = runner.merge_guard(7, {"pr": 12, "head_sha": pr.head}) or ""
        self.assertIn("3000", report)
        self.assertIn(pr.head[:7], report)
