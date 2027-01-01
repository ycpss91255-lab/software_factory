import json
import subprocess

import _paths
from test_approve_in_process import ApprovalCase
from test_merge_stale_base import QueryScreens
from test_whitelist_approval import APPROVAL, BASE, G, POLICY, RECORD, RELAXED, STRICT, snapshot


class PolicyScreens(QueryScreens):
    def __init__(self, new, approved):
        super().__init__()
        self.failures = {}
        self.data = snapshot((POLICY, BASE, new))
        self.recorded.append(dict(author=dict(login="adm"), body=RECORD["body"]))
        self.approved = approved

    def run(self, argv, **kw):
        if argv[0] == "git" and "-U8" in argv:
            return subprocess.CompletedProcess(argv, 0, self.data["diff"], "")
        return super().run(argv, **kw)

    def gh(self, args, env):
        if args[:2] == ["pr", "diff"]:
            return self.data["diff"]
        if any("/contents/" + POLICY in arg for arg in args):
            return self.data["sources"][POLICY] if self.final_head in str(args) else BASE
        out = super().gh(args, env)
        if args[:2] == ["api", "graphql"]:
            response = json.loads(out)
            pull = response["data"]["repository"]["pullRequest"]
            if "files" in pull:
                pull["files"].update(totalCount=1, nodes=self.data["files"])
                if self.approved:
                    body = APPROVAL.replace(G, self.final_head).replace("o/r/", self.repo + "/")
                    comments = pull["comments"]
                    comments["nodes"].append(dict(author=dict(login="lead-acct"), body=body))
                    comments["totalCount"] += 1
                return json.dumps(response)
        return out


class WhitelistFlowTest(ApprovalCase):
    def test_rerun_after_approval_merges(self):
        tmp = _paths.tmpdir()
        self.screen = PolicyScreens(RELAXED, False)
        rc, result = self.cli(tmp)
        self.assertNotEqual(rc, 0, result)
        self.assertEqual(self.screen.attempts, 0)
        self.screen.approved = True
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.attempts, 1)

    def test_merge_waits_for_approval_and_reports_removed_check(self):
        for new, approved, allowed in [(STRICT, False, True), (RELAXED, True, True), (RELAXED, False, False)]:
            with self.subTest(approved=approved, allowed=allowed):
                self.screen = PolicyScreens(new, approved)
                rc, result = self.cli(_paths.tmpdir())
                self.assertEqual(self.screen.attempts, int(allowed), self.screen.comments[-1:])
                if allowed:
                    self.assertEqual(rc, 0, result)
                    self.assertNotIn("ready-for-human", self.screen.issue_labels)
                else:
                    self.assertNotEqual(rc, 0)
                    self.assertIn("ready-for-human", result["report"])
                    report = "\n".join(self.screen.comments)
                    self.assertIn("stash_builder", report)
                    self.assertRegex(report, "no_push|推送|推到遠端")
                    self.assertRegex(report, "移除|取消|不再|拿掉|刪除|少了|省略|略過|跳過")
