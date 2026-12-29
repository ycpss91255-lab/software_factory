import json
from _snapshot_gh import snapshot_reply
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402

MSG = "test(x): red — 新行為（#7）\n\n指令：\n  t\n"


class G:
    def __init__(self, author):
        self.author = author

    def gh(self, *a):
        if a[:2] in (("pr", "view"), ("api", "graphql")):
            return snapshot_reply(a, {"title": "T", "body": "B", "comments": [], "files": [],
                               "commits": [{"oid": "abc", "messageHeadline": "x", "messageBody": ""}]})
        if a[:2] == ("pr", "diff"):
            return ""
        commit = {"message": MSG}
        if self.author is not None:
            commit["author"] = self.author
        return json.dumps({"commit": commit, "files": []})


class SnapshotAuthorTest(unittest.TestCase):
    def test_commit_carries_the_author_email_from_rest(self):
        c = lead_run.fetch_snapshot(G({"name": "tw", "email": "11+tw-acct@users.noreply.github.com"}), "o/r", 3)["commits"][0]
        self.assertEqual(c["author_email"], "11+tw-acct@users.noreply.github.com")

    def test_missing_author_gives_empty_email(self):
        c = lead_run.fetch_snapshot(G(None), "o/r", 3)["commits"][0]
        self.assertEqual(c["author_email"], "")


if __name__ == "__main__":
    unittest.main()
