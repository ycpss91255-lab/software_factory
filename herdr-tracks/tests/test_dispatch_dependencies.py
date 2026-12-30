import json
import os
from unittest.mock import Mock, patch

from test_expand import Env, FakeGh, issue
from init_helpers import fake_gh_env, fake_gh_login


def setUpModule():
    fake_gh_login()


class BatchDispatchDependencyTest(Env):
    def test_closed_dependency_without_merge_does_not_block_batch(self):
        issues = {2: issue(2, blocked_by=[(781, "CLOSED")]),
                  781: {**issue(781, state="CLOSED"), "closedByPullRequestsReferences": {"nodes": []}}}
        self.gh = FakeGh(issues)
        replies = "".join(
            f"*' number={n} '*) printf '%s\\n' '{json.dumps({'data': {'repository': {'issue': data}}})}'; exit 0 ;;\n"
            for n, data in issues.items())
        script = ('#!/bin/sh\ncase "$1 $2" in\n'
                  '"issue view") echo \'{"body":"","comments":[],"labels":[]}\' ; exit 0 ;;\n'
                  '"pr list") echo "[]"; exit 0 ;;\n'
                  '"auth token") printf \'fake-%s\\n\' "$4"; exit 0 ;;\n'
                  '"api user") printf \'%s\\n\' "${GH_TOKEN#fake-}"; exit 0 ;;\nesac\n'
                  'case " $* " in\n' + replies + 'esac\nexit 1\n')
        with patch.dict(os.environ, {"PATH": fake_gh_env(self.tmp, script)["PATH"]}):
            rc, out, err = self.batch("2:demo")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [2], out + err)


class SingleDispatchTest(Env):
    def dispatch_one(self, *extra):
        self.herdr = Mock(wraps=self.herdr)
        rc, out, err = self.call("dispatch", "--config", self.cfg, "--issue", "2", "--slug", "demo",
                                 "--ws", self.ws, "--cwd", self.tmp, "--state", self.state, *extra)
        return rc, out + err

    def blocked_output(self):
        rc, output = self.dispatch_one()
        self.assertEqual(self.launched, [], output)
        for call in self.herdr.call_args_list:
            self.assertNotRegex(" ".join(call.args[0]), r"\btab (?:create|new)\b")
        self.assertNotEqual(rc, 0, output)
        self.assertRegex(output, r"\b781\b")
        return output

    def test_open_dependency_prevents_launch(self):
        self.gh = FakeGh({2: issue(2, body="Blocked by #781"), 781: issue(781)})
        self.blocked_output()

    def test_open_github_relation_prevents_launch(self):
        self.gh = FakeGh({2: issue(2, blocked_by=[(781, "OPEN")]), 781: issue(781)})
        self.blocked_output()

    def test_open_sub_issue_prevents_launch(self):
        self.gh = FakeGh({2: issue(2, subs=[(781, "OPEN")]), 781: issue(781)})
        self.blocked_output()

    def test_closed_without_merge_requires_confirmation(self):
        prior = issue(781, state="CLOSED")
        prior["closedByPullRequestsReferences"] = {
            "nodes": [{"number": 782, "state": "CLOSED", "merged": False, "mergedAt": None}]}
        self.gh = FakeGh({2: issue(2, body="Blocked by #781"), 781: prior})
        self.assertRegex(self.blocked_output(), r"確認|(?i:confirm)")

    def test_closed_github_relation_without_merge_requires_confirmation(self):
        pulls = {"nodes": [{"number": 782, "state": "CLOSED", "merged": False, "mergedAt": None}]}
        target = issue(2, blocked_by=[(781, "CLOSED")])
        target["blockedBy"]["nodes"][0]["closedByPullRequestsReferences"] = pulls
        self.gh = FakeGh({2: target, 781: {**issue(781, state="CLOSED"), "closedByPullRequestsReferences": pulls}})
        self.assertRegex(self.blocked_output(), r"確認|(?i:confirm)")

    def test_closed_without_any_pull_request_requires_confirmation(self):
        prior = {**issue(781, state="CLOSED"), "closedByPullRequestsReferences": {"nodes": []}}
        self.gh = FakeGh({2: issue(2, body="Blocked by #781"), 781: prior})
        self.assertRegex(self.blocked_output(), r"確認|(?i:confirm)")

    def test_merged_dependency_allows_dispatch_without_reason(self):
        pulls = {"nodes": [
            {"number": 782, "state": "CLOSED", "merged": False, "mergedAt": None},
            {"number": 784, "state": "MERGED", "merged": True, "mergedAt": "2026-12-30T00:00:00Z"}]}
        target = issue(2, body="Blocked by #781", blocked_by=[(781, "CLOSED")])
        target["blockedBy"]["nodes"][0]["closedByPullRequestsReferences"] = pulls
        self.gh = FakeGh({2: target, 781: {**issue(781, state="CLOSED"), "closedByPullRequestsReferences": pulls}})
        rc, output = self.dispatch_one()
        self.assertEqual(rc, 0, output)
        self.assertEqual(self.launched, [2])

    def test_blank_reason_does_not_allow_dispatch(self):
        self.gh = FakeGh({2: issue(2, body="Blocked by #781"), 781: issue(781)})
        try:
            rc, output = self.dispatch_one("--reason", "  ")
        except SystemExit as exc:
            rc, output = exc.code, ""
        self.assertNotEqual(rc, 0, output)
        self.assertEqual(self.launched, [], output)

    def test_unreadable_dependency_prevents_launch(self):
        self.gh = FakeGh({2: issue(2, body="Blocked by #781")}, fail=[781])
        self.blocked_output()

    def test_unreadable_dependency_prevents_launch_even_with_reason(self):
        self.gh = FakeGh({2: issue(2, body="Blocked by #781")}, fail=[781])
        rc, output = self.dispatch_one("--reason", "接手的 PR 已合併")
        self.assertNotEqual(rc, 0, output)
        self.assertEqual(self.launched, [], output)

    def test_unreadable_target_prevents_launch(self):
        self.gh = FakeGh({}, fail=[2])
        rc, output = self.dispatch_one()
        self.assertEqual(self.launched, [], output)
        self.assertNotEqual(rc, 0, output)

    def test_prose_dependency_prompts_to_add_relation(self):
        self.gh = FakeGh({2: issue(2, body="請等 #781 合併後再做。"), 781: issue(781)})
        output = self.blocked_output()
        self.assertIn("Blocked by", output)
        self.assertIn("781", output)

    def test_reason_confirms_closed_dependency_without_merge(self):
        import json

        prior = {**issue(781, state="CLOSED"), "closedByPullRequestsReferences": {"nodes": []}}
        self.gh = FakeGh({2: issue(2, body="Blocked by #781"), 781: prior})
        reason = "已核對由另一個 issue 接手並合併"
        try:
            rc, output = self.dispatch_one("--reason", reason)
        except SystemExit as exc:
            self.fail(f"dispatch --reason 被拒絕，退出碼 {exc.code}")
        self.assertEqual(rc, 0, output)
        self.assertEqual(self.launched, [2])
        with open(self.state, encoding="utf-8") as stream:
            self.assertIn(reason, json.dumps(json.load(stream), ensure_ascii=False))

    def test_reason_allows_dispatch_and_is_recorded(self):
        import json

        self.gh = FakeGh({2: issue(2, body="Blocked by #781"), 781: issue(781)})
        reason = "本次只核對文件，無需等待程式合併"
        try:
            rc, output = self.dispatch_one("--reason", reason)
        except SystemExit as exc:
            self.fail(f"dispatch --reason 被拒絕，退出碼 {exc.code}")
        self.assertEqual(rc, 0, output)
        self.assertEqual(self.launched, [2])
        with open(self.state, encoding="utf-8") as stream:
            self.assertIn(reason, json.dumps(json.load(stream), ensure_ascii=False))
