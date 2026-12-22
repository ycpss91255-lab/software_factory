import json
import unittest

import _paths  # noqa: F401
import lead_io


class IssueReads(unittest.TestCase):
    def setUp(self):
        self.views = []
        self.fail_next = False
        self.version = "old"
        self.io = lead_io.LeadIO("org/repo", "lead", run=self.run_gh)

    def run_gh(self, cmd, env=None, stdin=None):
        if cmd[1] in ("auth", "api"):
            return 0, "lead"
        if cmd[1:3] in (["issue", "comment"], ["issue", "edit"]):
            self.version = "new"
            return 0, ""
        self.assertEqual(cmd[:3], ["gh", "issue", "view"])
        fields = cmd[cmd.index("--json") + 1].split(",")
        self.views.append((cmd[3], set(fields)))
        if self.fail_next:
            self.fail_next = False
            return 1, "permission denied"
        body = f"{cmd[3]}-{self.version}"
        data = dict(body=body, labels=[dict(name="bug")],
                    comments=[dict(body="note", author=dict(login="lead"), url="link")])
        if "--jq" in cmd and len(fields) == 1:
            return 0, dict(body=body, labels='["bug"]', comments='["note"]')[fields[0]]
        return 0, json.dumps({key: data[key] for key in fields})

    def test_reuse_issue_fields_after_retry(self):
        self.fail_next = True
        with self.assertRaises(lead_io.GhError):
            self.io.issue_body(793)
        self.assertEqual(self.io.issue_body(793), "793-old")
        self.assertEqual(self.io.labels(793), ["bug"])
        self.assertEqual(self.io.issue_comments(793), ["note"])
        self.assertEqual(self.io.issue_body(794), "794-old")
        self.assertEqual(self.io.issue_comments(793), ["note"])
        self.assertEqual([n for n, _ in self.views], ["793", "793", "794"])
        self.assertTrue({"body", "labels", "comments"} <= self.views[1][1])

    def test_reload_once_after_issue_write(self):
        writes = (self.io.comment, self.io.add_label, self.io.remove_label)
        for issue, write in enumerate(writes, 800):
            with self.subTest(write=write.__name__):
                self.version = "old"
                self.assertEqual(self.io.issue_body(issue), f"{issue}-old")
                before = len(self.views)
                write(issue, "bug")
                self.assertEqual(len(self.views), before)
                self.assertEqual(self.io.issue_body(issue), f"{issue}-new")
                self.assertEqual(len(self.views), before + 1)
                self.assertEqual(self.io.issue_body(issue), f"{issue}-new")
                self.assertEqual(len(self.views), before + 1)
