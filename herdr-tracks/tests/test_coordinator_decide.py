"""coordinator 的決定要記錄到 issue／PR（#377）：使用者與 coordinator 在對話中討論，決定後由 coordinator 以 decide
記錄到相關 issue／PR，標明實際決定者（owner 或 coordinator）；--decision 轉給 lead 的決定預設標成 coordinator 決定，
只有明確 --decided-by owner 才標成 owner 決定。

抓得到：標題或角色錯誤、缺依據、沒指定就標成 owner、決定改了卻沿用審查結果。
抓不到：GitHub 寫入延遲、標成 owner 的決定是否真的來自使用者。"""
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
import decisions  # noqa: E402
import lead_run  # noqa: E402
import round_restart as rr  # noqa: E402

LEAD = "lead-acct"
URL = "https://github.com/o/r/issues/7"


class FakeIO:
    """記下留言；issue_comment_records 回預設的留言（作者與內文）。"""

    def __init__(self, records=(), user=LEAD):
        self.records = list(records)
        self.gh_user = user
        self.posted = []

    def issue_comment_records(self, issue):
        return list(self.records)

    def comment(self, issue, body):
        self.posted.append(("issue", issue, body))
        self.records.append({"author": self.gh_user, "body": body})
        return f"{URL}#issuecomment-{len(self.posted)}"

    def pr_comment(self, pr, body):
        self.posted.append(("pr", pr, body))
        return f"https://github.com/o/r/pull/{pr}#issuecomment-{len(self.posted)}"


class CoordinatorCommentTest(unittest.TestCase):
    def test_title_role_basis_and_marker(self):
        body = decisions.coordinator_comment("return", "依 AGENTS.md 的範圍規則", "退回補測試", "2026-12-05")
        self.assertTrue(body.startswith("coordinator 決定（2026-12-05）"))
        self.assertIn("決定：退回補測試", body)
        self.assertIn("依據：依 AGENTS.md 的範圍規則", body)
        self.assertIn("類型：return", body)
        self.assertRegex(body, r"\[decision:coordinator-[0-9a-f]{10}\]")
        self.assertNotIn("owner", body)

    def test_bypass_missing_basis_is_refused(self):
        for basis in ("", "   ", None):
            with self.subTest(basis=basis):
                with self.assertRaises(ValueError):
                    decisions.coordinator_comment("approve", basis, "通過", "2026-12-05")

    def test_bypass_kinds_reserved_for_owner_are_refused(self):
        for kind in ("merge", "destructive", "亂寫"):
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError):
                    decisions.coordinator_comment(kind, "依 contract", "合併", "2026-12-05")

    def test_coordinator_authority(self):
        """沿用既有權限表（#121：seam 變更由 admin 同意）：coordinator 只能 approve、reject、return。"""
        for kind in ("approve", "reject", "return"):
            self.assertTrue(decisions.can_decide("coordinator", kind), kind)
        for kind in ("skip", "scope_change", "seam_change", "destructive", "merge"):
            self.assertFalse(decisions.can_decide("coordinator", kind), kind)

    def test_bypass_decide_by_coordinator_with_owner_only_kind_is_refused(self):
        for kind in ("skip", "scope_change", "seam_change", "destructive", "merge"):
            with self.subTest(kind=kind):
                io = FakeIO()
                with self.assertRaises(ValueError):
                    coordinator.decide(io, "issue", 7, kind, "依 contract", "接受 PR 少做第三項", date="2026-12-05")
                self.assertEqual(io.posted, [])
                coordinator.decide(io, "issue", 7, kind, "使用者在對話中同意", "接受 PR 少做第三項", date="2026-12-05", by="owner")
                self.assertTrue(io.posted[0][2].startswith("owner 決定（"))

    def test_marker_matches_the_forwarded_decision(self):
        """decide 與 --decision 轉給 lead 的同一段文字用同一個標記，lead 不會重貼。"""
        body = decisions.coordinator_comment("approve", "依 contract", "允許改用 docker run", "2026-12-05")
        self.assertIn(decisions.marker(decisions.coordinator_id("允許改用 docker run")), body)


class DecideTest(unittest.TestCase):
    def test_decide_posts_on_issue_or_pr(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "approve", "依 rules.md", "通過", date="2026-12-05")
        coordinator.decide(io, "pr", 12, "return", "依 rules.md", "退回補測試", date="2026-12-05")
        self.assertEqual([(k, n) for k, n, _ in io.posted], [("issue", 7), ("pr", 12)])
        self.assertTrue(all(b.startswith("coordinator 決定（2026-12-05）") for _, _, b in io.posted))

    def test_decide_by_owner_names_the_owner(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "merge", "使用者在對話中同意", "先合併 #12", date="2026-12-05", by="owner")
        body = io.posted[0][2]
        self.assertTrue(body.startswith("owner 決定（2026-12-05）"))
        self.assertIn(decisions.marker(decisions.decision_id("owner", "先合併 #12")), body)

    def test_bypass_decide_defaults_to_coordinator(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "approve", "依 rules.md", "通過", date="2026-12-05")
        self.assertNotIn("owner", io.posted[0][2])

    def test_decide_refuses_private_text(self):
        io = FakeIO()
        with self.assertRaises(ValueError):
            coordinator.decide(io, "issue", 7, "approve", "依 rules.md", "寄到 someone" + "@" + "example.com", date="2026-12-05")
        self.assertEqual(io.posted, [])

    def test_cli_decide_requires_basis(self):
        with self.assertRaises(SystemExit):
            coordinator.main(["decide", "--config", "/nonexistent.toml", "--issue", "7", "--kind", "approve", "通過"])


class ForwardedDecisionTest(unittest.TestCase):
    def test_plain_decision_is_recorded_as_coordinator_decision(self):
        io = FakeIO()
        self.assertIsNone(lead_run.apply_decision(io, 7, "允許改用 docker run"))
        body = io.posted[0][2]
        self.assertTrue(body.startswith("coordinator 決定（"))
        self.assertRegex(body, r"\[decision:coordinator-[0-9a-f]{10}\]")

    def test_bypass_plain_decision_is_never_marked_owner(self):
        io = FakeIO()
        lead_run.apply_decision(io, 7, "允許")
        self.assertNotIn("owner 決定", io.posted[0][2])
        self.assertNotIn("[decision:owner-", io.posted[0][2])

    def test_same_coordinator_decision_is_not_posted_twice(self):
        body = decisions.coordinator_comment("approve", "依 contract", "允許", "2026-12-05")
        io = FakeIO([{"author": LEAD, "body": body}])
        lead_run.apply_decision(io, 7, "允許")
        self.assertEqual(io.posted, [])

    def test_explicit_owner_decision_names_the_owner(self):
        io = FakeIO()
        self.assertIsNone(lead_run.apply_decision(io, 7, "允許", by="owner"))
        self.assertTrue(io.posted[0][2].startswith("owner 決定（"))
        self.assertIn(decisions.marker(decisions.decision_id("owner", "允許")), io.posted[0][2])

    def test_owner_decision_recorded_by_decide_is_not_reposted(self):
        body = decisions.decision_comment("owner", "scope_change", "使用者同意", "允許", "2026-12-05")
        io = FakeIO([{"author": LEAD, "body": body}])
        lead_run.apply_decision(io, 7, "允許", by="owner")
        self.assertEqual(io.posted, [])

    def test_errors_are_reported_not_raised(self):
        class Bad(FakeIO):
            def comment(self, issue, body):
                raise lead_run.lead_io.GhError("gh 失敗")
        self.assertIn("gh 失敗", lead_run.apply_decision(Bad(), 7, "允許"))
        self.assertTrue(lead_run.apply_decision(FakeIO(), 7, "   "))
        self.assertTrue(lead_run.apply_decision(FakeIO(), 7, "允許", by="admin"))


class LeadRunCommandTest(unittest.TestCase):
    def test_owner_is_passed_only_when_explicit(self):
        plain = coordinator.lead_run_command("/c.toml", 7, "demo", "/w", "/w/src", decision="允許")
        self.assertNotIn("--decided-by", plain)
        owner = coordinator.lead_run_command("/c.toml", 7, "demo", "/w", "/w/src", decision="允許", decided_by="owner")
        self.assertIn("--decided-by owner", owner)

    def test_cli_decided_by_rejects_other_roles(self):
        for bad in ("admin", "lead", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit):
                    lead_run.main(["--config", "/c.toml", "--issue", "7", "--slug", "d", "--ws", "/w", "--cwd", "/w",
                                   "--decision", "x", "--decided-by", bad])


class DecisionKeyTest(unittest.TestCase):
    """決定綁進輪次（#358）：標記改成 coordinator- 之後，coordinator 的決定同樣要讓同一個 head 重開審查。"""

    def test_coordinator_decision_changes_the_key(self):
        c = [(1, decisions.coordinator_id("只改 PR 對照表"), "coordinator 決定：只改 PR 對照表")]
        self.assertIsNotNone(rr.decision_key(c))
        self.assertNotEqual(rr.decision_key(c), rr.decision_key([(1, decisions.decision_id("owner", "只改 PR 對照表"),
                                                                 "coordinator 決定：只改 PR 對照表")]))

    def test_lead_decisions_still_do_not_count(self):
        self.assertIsNone(rr.decision_key([(0, "i7-approve-abc123", "lead 決定：通過")]))
        c = [(1, "coordinator-0123456789", "x")]
        self.assertEqual(rr.decision_key([(0, "i7-approve-abc123", "通過")] + c), rr.decision_key(c))


if __name__ == "__main__":
    unittest.main()
