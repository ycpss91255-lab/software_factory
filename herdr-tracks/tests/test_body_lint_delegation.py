import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_body_lint import APPROVAL_LINK, GATES, PRODUCT_SEAM, issue


RECORD = ".herdr-tracks/upgrade-delegation.json"
PROOFS = {
    "現有行為": "一般使用者傳入空字串會取得空清單",
    "未涵蓋": "改成回傳 None 後執行 unittest 仍顯示 Ran 12 tests, OK",
    "測試範圍": "只新增產品案例，不刪除或弱化既有測試，也不測試測試工具",
}


class DelegatedApprovalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        (self.ws / "sf.toml").write_text('[forge]\nrepo = "org/demo"\n')
        self.record = self.ws / RECORD
        self.record.parent.mkdir()
        self.upgrade = dict(workspace=str(self.ws), date="2026-12-31", allowed=["app"])
        self.grant = dict(self.upgrade, test_approval={"repo": "org/demo"})
        self.approval = f"委託核准：coordinator\n委託記錄：{RECORD}\n" + "\n".join(
            f"{key}：{value}" for key, value in PROOFS.items())

    def lint(self, approval, grant, role="coordinator", inline=False):
        if grant is None:
            self.record.unlink(missing_ok=True)
        else:
            self.record.write_text(grant if isinstance(grant, str) else json.dumps(grant))
        env = dict(os.environ, HERDR_TRACKS_ROLE=role or "")
        if role is None:
            for mark in ("HERDR_TRACKS_AGENT", "HERDR_TRACKS_ROLE"):
                env.pop(mark, None)
        before = self.record.read_bytes() if self.record.exists() else None
        body = self.ws / "issue.md"
        change = "新增 tests/test_demo.py 的空輸入案例。"
        extra = "\n\n" + approval
        if inline:
            change, extra = change + extra, ""
        body.write_text(issue(seams_text=PRODUCT_SEAM, extra=extra).replace("新增解析函式。", change))
        result = subprocess.run(
            [sys.executable, "-I", os.path.join(GATES, "body_lint.py"), "issue",
             str(body), "--ws", str(self.ws)], text=True, capture_output=True, env=env)
        self.assertEqual(self.record.read_bytes() if self.record.exists() else None, before)
        return result.returncode, result.stdout.split("範例（")[0] + result.stderr

    def reject(self, approval, grant, reason, role="coordinator"):
        code, message = self.lint(approval, grant, role)
        self.assertEqual(code, 1, message)
        self.assertRegex(message, reason)

    def test_coordinator_with_matching_grant_and_evidence(self):
        code, message = self.lint(self.approval, self.grant)
        self.assertEqual(code, 0, message)

    def test_delegation_requires_live_repo_specific_test_grant(self):
        for label, grant, reason in (
            ("missing", None, "委託記錄|委託紀錄"),
            ("upgrade only", self.upgrade, "測試委託|核准純測試|測試核准"),
            ("other repo", dict(self.upgrade, test_approval={"repo": "org/other"}), "repo|儲存庫"),
        ):
            with self.subTest(label):
                self.reject(self.approval, grant, reason)
        self.reject(self.approval.replace(f"委託記錄：{RECORD}\n", ""), self.grant, "委託記錄|委託紀錄")

    def test_revocation_takes_effect_on_next_check(self):
        code, message = self.lint(self.approval, self.grant)
        self.assertEqual(code, 0, message)
        self.reject(self.approval, None, "委託記錄|委託紀錄|撤回")

    def test_each_condition_requires_evidence(self):
        for key, value in PROOFS.items():
            for missing in (value, f"{key}：{value}"):
                with self.subTest(missing=missing):
                    self.reject(self.approval.replace(missing, ""), self.grant, key)

    def test_placeholder_is_reported_as_missing_evidence(self):
        for key, value in PROOFS.items():
            for placeholder in ("無", "TBD", "N/A"):
                with self.subTest(key=key, placeholder=placeholder):
                    self.reject(self.approval.replace(value, placeholder), self.grant, key)

    def test_writers_cannot_claim_coordinator_approval(self):
        for role in ("builder", "test_writer"):
            with self.subTest(role=role):
                self.reject(self.approval, self.grant, "coordinator|角色|" + role, role)

    def test_delegation_cannot_use_personal_approval_field(self):
        personal = "使用者核准：" + APPROVAL_LINK
        code, message = self.lint(personal, None)
        self.assertEqual(code, 0, message)
        self.reject(self.approval.replace("委託核准：coordinator", personal),
                    self.grant, "委託核准")

    def test_personal_approval_inside_code_fence_remains_valid(self):
        code, message = self.lint(f"```text\n使用者核准：{APPROVAL_LINK}\n```", None)
        self.assertEqual(code, 0, message)

    def test_personal_approval_stands_beside_a_quoted_delegation_example(self):
        example = f"```text\n{self.approval}\n```"
        code, message = self.lint(example, None)
        self.assertEqual(code, 1, message)
        code, message = self.lint(f"使用者核准：{APPROVAL_LINK}\n\n{example}", None)
        self.assertEqual(code, 0, message)

    def test_record_in_content_is_not_a_product_change(self):
        code, message = self.lint(self.approval, None, inline=True)
        self.assertEqual(code, 1, message)
        self.assertRegex(message, "委託記錄|委託紀錄")

    def test_unmarked_coordinator_environment_is_accepted(self):
        code, message = self.lint(self.approval, self.grant, role=None)
        self.assertEqual(code, 0, message)

    def test_approver_field_must_name_coordinator(self):
        for approver in ("builder", "test_writer", ""):
            with self.subTest(approver=approver):
                self.reject(self.approval.replace("委託核准：coordinator", "委託核准：" + approver),
                            self.grant, "coordinator|核准者|角色", role=None)

    def test_record_elsewhere_is_not_a_delegation(self):
        decoy = self.ws / ".box" / "grant.json"
        decoy.parent.mkdir()
        decoy.write_text(json.dumps(self.grant))
        for path in (".box/grant.json", str(decoy), ".herdr-tracks/../.box/grant.json"):
            with self.subTest(path=path):
                self.reject(self.approval.replace(RECORD, path), None, "委託記錄|委託紀錄")

    def test_message_identifies_which_conditions_are_missing(self):
        messages = {key: self.lint(self.approval.replace(f"{key}：{value}", ""), self.grant)[1]
                    for key, value in PROOFS.items()}
        self.assertEqual(len(set(messages.values())), len(PROOFS), messages)
        approval = self.approval
        for key in ("現有行為", "測試範圍"):
            approval = approval.replace(f"{key}：{PROOFS[key]}", "")
        code, message = self.lint(approval, self.grant)
        self.assertEqual(code, 1, message)
        self.assertIn("現有行為", message)
        self.assertIn("測試範圍", message)

    def test_unusable_record_is_reported_without_a_crash(self):
        for grant in ("{", "[]", dict(self.upgrade, test_approval="org/demo")):
            with self.subTest(grant=grant):
                self.reject(self.approval, grant, "委託記錄|委託紀錄|測試委託|測試核准|核准純測試")
                self.assertNotIn("Traceback", self.lint(self.approval, grant)[1])

    def test_product_path_on_evidence_continuation_requires_record(self):
        approval = self.approval.replace(
            PROOFS["未涵蓋"], "改壞解析後既有測試仍通過。\n  修改位置為 src/parser.py")
        code, message = self.lint(approval, None, inline=True)
        self.assertEqual(code, 1, message)
        self.assertRegex(message, "委託記錄|委託紀錄")

    def test_product_path_in_evidence_is_not_a_product_change(self):
        approval = self.approval.replace(f"委託記錄：{RECORD}\n", "").replace(
            PROOFS["未涵蓋"], "將 src/parser.py 改成回傳 None 後 unittest 仍顯示 OK")
        code, message = self.lint(approval, self.grant, inline=True)
        self.assertEqual(code, 1, message)
        self.assertRegex(message, "委託記錄|委託紀錄")
