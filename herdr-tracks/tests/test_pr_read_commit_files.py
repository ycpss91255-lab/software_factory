import unittest
from urllib.parse import parse_qs, urlsplit

import _paths  # noqa: F401
import lead_io
import test_pr_read_drift as drift


def broken_second_page(error):
    pr = drift.small()
    pr.commit_files[pr.head] = [dict(filename=f"docs/{i}.md") for i in range(301)]
    read = pr.gh

    def gh(*args):
        url = urlsplit(next((a for a in args if f"/commits/{pr.head}" in a), ""))
        if url.path and ("--paginate" in args or parse_qs(url.query).get("page", ["1"]) != ["1"]):
            raise lead_io.GhError(error)
        return read(*args)

    pr.gh = gh
    return pr


class CommitFilePages(unittest.TestCase):
    def test_second_page_failure_stops(self):
        pr = broken_second_page("HTTP 422 page 2")
        report = drift.stopped(self, pr)
        self.assertRegex(report, r"已讀\s*[1-9]\d*")
        self.assertIn(pr.head[:7], report)
