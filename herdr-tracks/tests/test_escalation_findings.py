import json
from pathlib import Path
import unittest
from unittest import mock

import _paths
import lead
import lead_io
from test_lead_io import FakeRun
from test_lead_run import GOOD_BUILD, SNAP, FakeDrive, FakeIO, finding, make, ok
from test_lead_resilience import HOME_PATH
from test_two_stage_review import two_stage


SUITE_PASSED = dict(context="full-suite", state="success", creator={"login": "fin-acct"},
                    description="test --all (exit 0) tests=1")


class EscalationFindings(unittest.TestCase):
    def report(self, *issues):
        tmp = _paths.tmpdir()
        self.record = Path(tmp, "box", "escalation-7.jsonl")
        sha = "a1b2c3d4" * 5
        findings = [{"file": f"a.py:{line}", "issue": issue, "fix": "補檢查", "severity": "blocker",
                     "repro": {"command": "python3 -I a.py", "output": "AssertionError", "sha": sha[:7]}}
                    for line, issue in enumerate(issues, 5)]
        drive = FakeDrive()
        drive.on("builder", ok(GOOD_BUILD))
        for axis in ("spec", "standards", "tester"):
            drive.on("review-" + axis if axis != "tester" else axis,
                     ok(finding(axis, findings if axis == "spec" else [])))
        snap = dict(SNAP, commits=[{"sha": sha, "subject": "docs(x): 說明（#7）", "body": "",
                                    "files": [{"path": "docs/a.md", "additions": 1, "deletions": 0}]}])
        runner, _, _ = make(tmp, drive=drive, io=FakeIO(snap=snap))
        self.capture(runner)

    def capture(self, runner):
        fake = FakeRun()
        fake.on("gh", "issue", "view", out="[]")
        sent = []

        def gh(cmd, env=None, stdin=None):
            if cmd[:3] == ["gh", "issue", "comment"]:
                sent.append(stdin)
                return 0, "https://github.com/o/r/issues/7#issuecomment-1"
            return fake(cmd, env, stdin)

        client = lead_io.LeadIO("o/r", fake.user, run=gh, verifier=runner.verify, box=runner.box)
        lead.run_issue(7, client, max_failures=0)
        self.assertEqual(len(sent), 1)
        self.body = sent[0]
        self.prose, _, data = self.body.partition("```json")
        self.items = json.loads(data.split("```")[0])["blockers"]

    def check_items(self, *reasons):
        self.assertEqual(len(self.items), len(reasons))
        for line, reason in enumerate(reasons, 5):
            matches = [item for item in self.items if f"a.py:{line}" in item]
            self.assertEqual(len(matches), 1)
            item = matches[0]
            self.assertIn(reason, item)
            self.assertIn(item.removesuffix("（https://github.com/o/r/issues/7）"), self.prose)

    def test_private_address_keeps_timeout_and_fix(self):
        address = "10" + ".0.0.7"
        self.report(f"連線至 {address} 逾時，請重試")
        self.assertNotIn(address, self.body)
        self.check_items("逾時，請重試")
        self.assertIn("連線至", self.items[0])
        self.assertIn("補檢查", self.items[0])

    def test_private_mail_keeps_timeout_and_fix(self):
        address = "user" + "@" + "example.com"
        self.report(f"寄信至 {address} 逾時，請重試")
        self.assertNotIn(address, self.body)
        self.check_items("逾時，請重試")
        self.assertIn("寄信至", self.items[0])
        self.assertIn("補檢查", self.items[0])

    def test_markdown_keeps_quoted_findings(self):
        for kind, content in (
            ("list", "檢查結果\n- 推測漏讀設定"),
            ("fence", "檢查結果\n~~~\n推測漏讀設定\n~~~"),
            ("heading", "推測漏讀設定\n## 決定\n- 檢查結果"),
        ):
            with self.subTest(kind=kind):
                self.report(content, "推測缺少出口")
                self.check_items("推測漏讀設定", "推測缺少出口")
                self.assertIn("檢查結果", next(item for item in self.items if "a.py:5" in item))
                for item in self.items:
                    self.assertIn("轉述，未驗證", item)

    def test_heading_in_plain_finding_keeps_quoted_neighbor(self):
        self.report("缺少入口\n## 決定\n- 檢查結果", "推測缺少出口")
        self.check_items("缺少入口", "推測缺少出口")
        for item in self.items:
            self.assertEqual("檢查結果" in item, "a.py:5" in item)
            self.assertEqual("轉述，未驗證" in item, "a.py:6" in item)

    def test_fence_in_plain_finding_keeps_reason(self):
        self.report("缺少入口\n~~~\n檢查結果\n~~~", "缺少出口")
        self.check_items("缺少入口", "缺少出口")
        for item in self.items:
            self.assertEqual("檢查結果" in item, "a.py:5" in item)
            self.assertNotIn("轉述，未驗證", item)

    def test_invalid_final_fix_keeps_location(self):
        final = dict(verdict="fixes", summary="需修正", fixes=["a.py:5：謝謝"])
        self.capture(two_stage(final=(final,)).r)
        self.assertNotIn("謝謝", self.body)
        self.check_items("final")
        self.assertRegex(self.items[0], "客套|贅字|開場白|禮貌|寒暄")

    def test_invalid_check_keeps_axis_and_id(self):
        from test_two_stage_review import SPEC_FAIL

        checks = [c if c["pass"] else dict(c, reason="謝謝") for c in SPEC_FAIL]
        self.capture(two_stage(spec=checks).r)
        self.assertNotIn("謝謝", self.body)
        self.assertEqual(len(self.items), 1)
        for part in (self.items[0], self.prose):
            self.assertIn("spec", part)
            self.assertIn("requirements_met", part)
            self.assertRegex(part, "客套|贅字|開場白|禮貌|寒暄")

    def test_multiline_finding_keeps_second_line(self):
        self.report("第一行\n圍欄內寫推測時整塊跳過")
        self.check_items("圍欄內寫推測時整塊跳過")
        self.assertIn("第一行", self.items[0])
        self.assertIn("轉述，未驗證", self.items[0])

    def test_repeat_final_reports_separate_fixes(self):
        from test_stale_verdict import HEAD_A, HEAD_B
        from test_two_stage_review import TWO

        fixes = ["a.py:5 缺少入口", "a.py:6 圍欄內寫推測時整塊跳過"]
        suite = "full-suite 失敗 (exit 1)"
        first = dict(verdict="fixes", summary="需修正", fixes=[suite])
        s = two_stage(final=(first, dict(first, fixes=fixes)))
        runner, _, _ = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, resolved=TWO,
                            patch_id_fn=lambda: "72d530d0613f")
        head = HEAD_A
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=head, head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=head)
        s.io.gh = lambda *args: json.dumps([[SUITE_PASSED]])
        runner.verify(7)
        head = HEAD_B
        s.io.snap = dict(s.io.snap, head_sha=head)
        self.capture(runner)
        self.assertNotIn(suite, self.body)
        self.check_items(*fixes)
        for item in self.items:
            self.assertEqual("轉述，未驗證" in item, fixes[1] in item)

    def test_rereviewed_final_reports_only_new_fixes(self):
        from test_stale_verdict import HEAD_A, HEAD_B
        from test_two_stage_review import TWO

        old = ["a.py:7 缺少出口", "full-suite 失敗 (exit 1)"]
        fixes = ["a.py:5 缺少入口", "a.py:6 圍欄內寫推測時整塊跳過"]
        first = dict(verdict="fixes", summary="需修正", fixes=old, return_reasons=["defect", "full_suite"])
        s = two_stage(final=(first, dict(first, fixes=fixes, return_reasons=["defect"])))
        runner, _, _ = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, resolved=TWO,
                            patch_id_fn=lambda: "72d530d0613f")
        head = HEAD_A
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=head, head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=head)
        s.io.gh = lambda *args: json.dumps([[SUITE_PASSED]])
        runner.verify(7)
        head = HEAD_B
        s.io.snap = dict(s.io.snap, head_sha=head)
        self.capture(runner)
        for item in old:
            self.assertNotIn(item, self.body)
        self.check_items(*fixes)
        for item in self.items:
            self.assertEqual("轉述，未驗證" in item, fixes[1] in item)

    def test_quoted_finding_keeps_both_neighbors(self):
        issues = ("缺少入口", "圍欄內寫推測時整塊跳過", "缺少出口")
        self.report(*issues)
        self.check_items(*issues)
        for item in self.items:
            self.assertEqual("轉述，未驗證" in item, issues[1] in item)

    def test_single_private_path(self):
        self.report(f"推測找不到 {HOME_PATH}/cfg")
        self.assertNotIn(HOME_PATH, self.body)
        self.check_items("推測找不到 ~/cfg")
        self.assertIn("轉述，未驗證", self.items[0])

    def test_only_invalid_findings_are_replaced(self):
        self.report("缺少入口", "謝謝", "缺少出口")
        self.assertNotIn("謝謝", self.body)
        self.check_items("缺少入口", "spec", "缺少出口")
        self.assertRegex(next(i for i in self.items if "a.py:6" in i), "客套|贅字|開場白|禮貌|寒暄")

    def test_all_invalid_findings_keep_their_sources(self):
        self.report("謝謝", "您好")
        self.assertNotRegex(self.body, "謝謝|您好")
        self.check_items("spec", "spec")
        for item in self.items:
            self.assertRegex(item, "客套|贅字|開場白|禮貌|寒暄")

    def test_local_record_preserves_original_findings_before_masking(self):
        issues = ("缺少入口", f"推測找不到 {HOME_PATH}/cfg", "謝謝")
        self.report(*issues)
        self.assertTrue(self.record.is_file())
        records = [json.loads(line)["escalation"] for line in self.record.read_text(encoding="utf-8").splitlines()]
        original = json.dumps(records, ensure_ascii=False)
        for issue in issues:
            self.assertIn(issue, original)

    def test_residual_private_finding_keeps_both_neighbors(self):
        lan = "10" + ".0.0.7"
        self.report(f"讀不到 {HOME_PATH}/cfg", f"連不到 {lan}", "缺少出口")
        self.assertNotIn(HOME_PATH, self.body)
        self.assertNotIn(lan, self.body)
        self.check_items("讀不到 ~/cfg", "a.py:6", "缺少出口")
        self.assertRegex(next(i for i in self.items if "a.py:6" in i), "連不到|內網 IP")

    def test_invalid_findings_name_their_own_source(self):
        axes = ("spec", "standards", "tester")
        original = finding
        reported = []

        def assign(axis, found):
            reported.extend(found)
            return original(axis, [row for owner, row in zip(axes, reported) if owner == axis])

        with mock.patch.dict(globals(), finding=assign):
            self.report("謝謝", "您好", "辛苦了")
        self.assertNotRegex(self.body, "謝謝|您好|辛苦了")
        self.check_items(*axes)
        for item in self.items:
            self.assertEqual(sum(axis in item for axis in axes), 1)

    def test_local_record_is_written_when_only_masking_changes_a_finding(self):
        issue = f"讀不到 {HOME_PATH}/cfg"
        self.report(issue, "缺少出口")
        self.assertNotIn(HOME_PATH, self.body)
        self.assertTrue(self.record.is_file())
        self.assertIn(issue, self.record.read_text(encoding="utf-8"))
