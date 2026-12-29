import json
import unittest

import _paths  # noqa: F401
import lead_io
from test_lead_io import FakeRun, mk
from test_merge_binding import BIND, SHA, pr_list, view


class MergeNotice(unittest.TestCase):
    def test_retry_closes_without_reposting_the_merge_notice(self):
        events, comments = [], []
        fake = FakeRun()
        fake.on("gh", "pr", "list", out=pr_list((12, SHA)))
        fake.on("gh", "pr", "view", seq=[view(state="MERGED")])

        def run(cmd, env=None, stdin=None):
            action = cmd[1:4]
            if action == ["issue", "view", "7"]:
                state = "CLOSED" if events.count("close") == 2 else "OPEN"
                if "--jq" in cmd:
                    return 0, json.dumps(comments)
                rows = [dict(row, author={"login": row["author"]}) for row in comments]
                return 0, json.dumps({"state": state, "comments": rows, "labels": [], "body": ""})
            if action == ["issue", "comment", "7"]:
                events.append("comment")
                url = "https://github.com/org/repo/issues/7#issuecomment-123"
                comments.append({"body": stdin, "url": url, "author": fake.user})
                return 0, url
            if action == ["issue", "close", "7"]:
                events.append("close")
                self.assertNotIn("--comment", cmd)
                return int(events.count("close") == 1), ""
            return fake(cmd, env, stdin)

        with self.assertRaises(lead_io.GhError):
            mk(run)[0].merge(7, BIND)
        self.assertEqual(events, ["comment", "close"])
        self.assertTrue(comments[0]["body"].startswith("結論："))
        self.assertIn("https://github.com/org/repo/pull/12", comments[0]["body"])
        mk(run)[0].merge(7, BIND)
        self.assertEqual(events, ["comment", "close", "close"])
