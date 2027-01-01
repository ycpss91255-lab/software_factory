import json

import _paths
import test_merge_stale_base
from test_approve_in_process import ApprovalCase


class OpenIssueScreens(test_merge_stale_base.QueryScreens):
    def __init__(self, failures):
        super().__init__()
        self.failures = dict(failures)
        self.closed = False

    def gh(self, args, env):
        if args[:2] == ["issue", "close"]:
            self.closed = True
            return ""
        out = super().gh(args, env)
        if args[:2] == ["issue", "view"]:
            return json.dumps(dict(json.loads(out), state="CLOSED" if self.closed else "OPEN"))
        if args[:2] == ["pr", "list"] and self.merged:
            return json.dumps([dict(pr, state="MERGED") for pr in json.loads(out)])
        return out


class NoticeScreens(OpenIssueScreens):
    def __init__(self):
        super().__init__({})
        self.sequence = []
        self.notices = []

    def gh(self, args, env):
        out = super().gh(args, env)
        if args[:2] == ["issue", "view"]:
            return json.dumps(dict(json.loads(out), comments=self.notices))
        return out

    def run(self, argv, **kw):
        if argv[:3] == ["gh", "issue", "comment"] and "herdr-tracks:merged-pr:" in kw["input"]:
            if not self.sequence:
                self.failures["issue comment"] = 1
            self.sequence.append(("notice", len(self.waits)))
        if argv[:3] == ["gh", "issue", "close"]:
            self.sequence.append(("close", len(self.waits)))
        result = super().run(argv, **kw)
        if argv[:3] == ["gh", "issue", "comment"] and result.returncode == 0:
            if "herdr-tracks:merged-pr:" in kw["input"]:
                self.notices.append(dict(author=dict(login=kw["env"]["GH_TOKEN"]), body=kw["input"]))
        return result


class CloseWaitTest(ApprovalCase):
    def test_deployment_requires_result_before_close(self):
        class Deployment(OpenIssueScreens):
            def gh(self, args, env):
                out = super().gh(args, env)
                if args[:2] == ["issue", "view"]:
                    data = json.loads(out)
                    data["body"] = data["body"].replace("demo 可用", "部署後由 coordinator 實測")
                    if self.merged and notice:
                        data["comments"].append(dict(author=dict(login="adm"), body=notice))
                    return json.dumps(data)
                return out

        for notice in ("", "完成"):
            with self.subTest(notice=notice):
                self.screen = Deployment({})
                rc, result = self.cli(_paths.tmpdir())
                self.assertTrue(self.screen.merged, result)
                self.assertFalse(self.screen.closed)
                self.assertIn("等待啟用", json.dumps(result, ensure_ascii=False) + "".join(self.screen.comments))

    def test_deployment_stays_open_after_merge_closes_issue(self):
        class AutoClosed(OpenIssueScreens):
            def gh(self, args, env):
                if args[:2] == ["issue", "reopen"]:
                    self.closed = False
                    return ""
                out = super().gh(args, env)
                if args[:2] == ["issue", "view"]:
                    data = json.loads(out)
                    data["body"] = data["body"].replace("demo 可用", "部署後由 coordinator 實測")
                    return json.dumps(data)
                return out

            def run(self, argv, **kw):
                result = super().run(argv, **kw)
                if argv[:3] == ["gh", "pr", "merge"] and result.returncode == 0:
                    self.closed = True
                return result

        self.screen = AutoClosed({})
        rc, result = self.cli(_paths.tmpdir())
        self.assertTrue(self.screen.merged, result)
        self.assertFalse(self.screen.closed)
        self.assertIn("等待啟用", json.dumps(result, ensure_ascii=False) + "".join(self.screen.comments))

    def test_merge_notice_retries_before_close(self):
        self.screen = NoticeScreens()
        self.completed(_paths.tmpdir())
        self.assertEqual(self.screen.failed, ["issue comment"])
        self.assertEqual(self.screen.waits, [60])
        self.assertEqual(self.screen.sequence, [("notice", 0), ("notice", 1), ("close", 1)])
        self.assertEqual(sum("herdr-tracks:merged-pr:" in c for c in self.screen.comments), 1)
        self.assertTrue(self.screen.closed)
        self.assertEqual(self.screen.attempts, 1)
        self.assertEqual(self.screen.events, [])

    def wait(self, seconds):
        if self.screen.failed:
            self.screen.waits.append(seconds)
            self.assertLessEqual(len(self.screen.waits), 100)
        super().wait(seconds)

    def finishes(self, failures):
        self.screen = OpenIssueScreens(failures)
        self.completed(_paths.tmpdir())
        failed = [op for op, count in failures.items() for _ in range(count)]
        self.assertTrue(self.screen.closed)
        self.assertEqual(self.screen.failed, failed)
        self.assertEqual(self.screen.waits, [60] * len(failed))
        self.assertEqual(self.screen.attempts, 1)
        self.assertEqual(self.screen.repeated, [])
        self.assertEqual(self.screen.events, [])
        self.assertTrue(self.screen.cleanup)

    def test_open_issue_is_closed_after_transient_failure(self):
        for op, count in (("issue state", 0), ("issue state", 1), ("issue close", 1)):
            with self.subTest(op=op, failures=count):
                self.finishes({op: count})
