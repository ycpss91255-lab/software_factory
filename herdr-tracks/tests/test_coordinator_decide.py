import unittest

import _paths  # noqa: F401
import coordinator  # noqa: E402
import decisions  # noqa: E402
import lead_run  # noqa: E402
import round_restart as rr  # noqa: E402

LEAD = "lead-acct"
URL = "https://github.com/o/r/issues/7"


class FakeIO:
    def __init__(self, records=(), user=LEAD):
        self.records = list(records)
        self.gh_user = user
        self.posted = []

    def issue_url(self, issue):
        return f"https://github.com/o/r/issues/{issue}"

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
        body = decisions.coordinator_comment("return", "依 AGENTS.md 的範圍規則 #7", "退回補測試", "2026-12-05")
        self.assertIn("coordinator 決定（2026-12-05）", body.splitlines())
        self.assertIn("決定：退回補測試", body)
        self.assertIn("依據：依 AGENTS.md 的範圍規則 #7", body)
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
                    decisions.coordinator_comment(kind, "依 contract.md:4", "合併", "2026-12-05")

    def test_coordinator_authority(self):
        for kind in ("approve", "reject", "return"):
            self.assertTrue(decisions.can_decide("coordinator", kind), kind)
        for kind in ("skip", "scope_change", "seam_change", "destructive", "merge"):
            self.assertFalse(decisions.can_decide("coordinator", kind), kind)

    def test_bypass_decide_by_coordinator_with_owner_only_kind_is_refused(self):
        for kind in ("skip", "scope_change", "seam_change", "destructive", "merge"):
            with self.subTest(kind=kind):
                io = FakeIO()
                with self.assertRaises(ValueError):
                    coordinator.decide(io, "issue", 7, kind, "依 contract.md:4", "接受 PR 少做第三項", date="2026-12-05")
                self.assertEqual(io.posted, [])
                coordinator.decide(io, "issue", 7, kind, "使用者在 #7 同意", "接受 PR 少做第三項", date="2026-12-05", by="owner")
                self.assertTrue(any(line.startswith("owner 決定（") for line in io.posted[0][2].splitlines()))

    def test_marker_matches_the_forwarded_decision(self):
        body = decisions.coordinator_comment("approve", "依 contract.md:4", "允許改用 docker run", "2026-12-05")
        self.assertIn(decisions.marker(decisions.coordinator_id("允許改用 docker run")), body)


class DecideTest(unittest.TestCase):
    def test_decide_redirects_description_edits_to_comments(self):
        for text in ("PR 描述補齊對照表", "更新 PR 描述的項數", "修改 issue 描述"):
            with self.subTest(text=text):
                io = FakeIO()
                with self.assertRaisesRegex(ValueError, "留言.*補充"):
                    coordinator.decide(io, "issue", 7, "return", URL, text)
                self.assertEqual(io.posted, [])
        for text in ("以 PR 留言補充對照表", "PR 描述已有對照表", "不需更新 issue 描述"):
            with self.subTest(text=text):
                io = FakeIO()
                coordinator.decide(io, "issue", 7, "return", URL, text)
                self.assertIn("決定：" + text, io.posted[0][2])

    def test_decide_judges_description_edits_per_item(self):
        rejected = ("接受缺口並記錄，先同步主線再重新審查。\n\n"
                    "1. 規則不允許改寫已推送的歷史，之後的審查不再以此退回。\n"
                    "2. 合併時不刪除或放寬斷言。\n"
                    "3. PR 描述補齊三組對照與目前的測試項數。\n"
                    "4. 遠端完整測試由 coordinator 重新執行。")
        with self.subTest(text=rejected):
            io = FakeIO()
            with self.assertRaisesRegex(ValueError, "留言.*補充"):
                coordinator.decide(io, "issue", 7, "return", URL, rejected)
            self.assertEqual(io.posted, [])
        for text in ("以 PR 留言作為補充紀錄，不需要修改。\n\n"
                     "1. 先前決定寫「PR 描述」的部分，改為以 PR 留言為準。\n"
                     "2. 之後的審查不再以 PR 描述未更新退回。",
                     "1. 修改測試後重新審查。\n2. PR 描述已有對照表。"):
            with self.subTest(text=text):
                io = FakeIO()
                coordinator.decide(io, "issue", 7, "return", URL, text)
                self.assertIn("決定：" + text, io.posted[0][2])

    def test_decide_rejects_edits_with_intervening_words(self):
        for text in (
            "請在 PR 描述中補齊對照表",
            "PR 描述的對照表補齊",
            "PR 描述的項數更新為 25",
            "更新 PR #972 的描述",
            "PR 描述要更新",
            "issue 描述一併修改",
        ):
            with self.subTest(text=text):
                io = FakeIO()
                with self.assertRaisesRegex(ValueError, "以留言補充"):
                    coordinator.decide(io, "issue", 7, "return", URL, text)
                self.assertEqual(io.posted, [])

    def test_decide_records_mentions_without_an_edit_request(self):
        for text in (
            "不應修改 PR 描述，請以留言補充",
            "禁止再修改 PR 描述，請以留言補充",
            "審查不得要求補齊 PR 描述",
            "不再要求 PR 描述補齊",
            "不應更新 PR 描述",
            "不能修改 PR 描述",
            "「請更新 PR 描述」的提議已駁回，請以留言補充",
            "PR 描述更新與否不影響審查",
        ):
            with self.subTest(text=text):
                io = FakeIO()
                coordinator.decide(io, "issue", 7, "return", URL, text)
                self.assertIn("決定：" + text, io.posted[0][2])

    def test_decide_comment_includes_acceptance(self):
        for acceptance in (None, "", "重跑兩次皆通過"):
            with self.subTest(acceptance=acceptance):
                io = FakeIO()
                args = ["decide", "--config", "demo.toml", "--issue", "7",
                        "--kind", "approve", "--basis", "依 rules.md:8", "通過"]
                if acceptance is not None:
                    args.extend(["--acceptance", acceptance])
                try:
                    result = coordinator.main(args, decide_io=io)
                except SystemExit as exc:
                    result = exc.code
                if not acceptance and result != 0:
                    self.assertEqual(io.posted, [])
                    continue
                self.assertEqual(result, 0)
                self.assertEqual(len(io.posted), 1)
                self.assertIn(f"驗收條件：{acceptance or '不變'}", io.posted[0][2].splitlines())

    def test_bypass_decide_blank_acceptance_is_not_left_blank(self):
        def run(acceptance):
            io = FakeIO()
            try:
                result = coordinator.main(["decide", "--config", "demo.toml", "--issue", "7", "--kind", "approve",
                                           "--basis", "依 rules.md:8", "--acceptance", acceptance, "通過"], decide_io=io)
            except SystemExit as exc:
                result = exc.code
            return result, [line for _, _, body in io.posted for line in body.splitlines()], len(io.posted)

        result, lines, count = run("重跑兩次皆通過")
        self.assertEqual((result, count), (0, 1))
        self.assertIn("驗收條件：重跑兩次皆通過", lines)
        for blank in ("   ", "\t", "\n"):
            with self.subTest(blank=blank):
                result, lines, count = run(blank)
                if result != 0:
                    self.assertEqual(count, 0)
                    continue
                self.assertEqual(count, 1)
                self.assertIn("驗收條件：不變", lines)

    def test_decide_posts_on_issue_or_pr(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "approve", "依 rules.md:8", "通過", date="2026-12-05")
        coordinator.decide(io, "pr", 12, "return", "依 rules.md:8", "退回補測試", date="2026-12-05")
        self.assertEqual([(k, n) for k, n, _ in io.posted], [("issue", 7), ("pr", 12)])
        self.assertTrue(all("coordinator 決定（2026-12-05）" in b.splitlines() for _, _, b in io.posted))

    def test_decide_by_owner_names_the_owner(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "merge", "使用者在 #7 同意", "先合併 #12", date="2026-12-05", by="owner")
        body = io.posted[0][2]
        self.assertIn("owner 決定（2026-12-05）", body.splitlines())
        self.assertIn(decisions.marker(decisions.decision_id("owner", "先合併 #12")), body)

    def test_bypass_decide_defaults_to_coordinator(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "approve", "依 rules.md:8", "通過", date="2026-12-05")
        self.assertNotIn("owner", io.posted[0][2])

    def test_decide_refuses_private_text(self):
        io = FakeIO()
        with self.assertRaises(ValueError):
            coordinator.decide(io, "issue", 7, "approve", "依 rules.md:8", "寄到 someone" + "@" + "example.com", date="2026-12-05")
        self.assertEqual(io.posted, [])

    def test_cli_decide_requires_basis(self):
        with self.assertRaises(SystemExit):
            coordinator.main(["decide", "--config", "/nonexistent.toml", "--issue", "7", "--kind", "approve", "通過"])


class ForwardedDecisionTest(unittest.TestCase):
    def test_plain_decision_is_recorded_as_coordinator_decision(self):
        io = FakeIO()
        self.assertIsNone(lead_run.apply_decision(io, 7, "允許改用 docker run"))
        body = io.posted[0][2]
        self.assertTrue(any(line.startswith("coordinator 決定（") for line in body.splitlines()))
        self.assertRegex(body, r"\[decision:coordinator-[0-9a-f]{10}\]")

    def test_bypass_plain_decision_is_never_marked_owner(self):
        io = FakeIO()
        lead_run.apply_decision(io, 7, "允許")
        self.assertNotIn("owner 決定", io.posted[0][2])
        self.assertNotIn("[decision:owner-", io.posted[0][2])

    def test_same_coordinator_decision_is_not_posted_twice(self):
        body = decisions.coordinator_comment("approve", "依 contract.md:4", "允許", "2026-12-05")
        io = FakeIO([{"author": LEAD, "body": body}])
        lead_run.apply_decision(io, 7, "允許")
        self.assertEqual(io.posted, [])

    def test_explicit_owner_decision_names_the_owner(self):
        io = FakeIO()
        self.assertIsNone(lead_run.apply_decision(io, 7, "允許", by="owner"))
        self.assertTrue(any(line.startswith("owner 決定（") for line in io.posted[0][2].splitlines()))
        self.assertIn(decisions.marker(decisions.decision_id("owner", "允許")), io.posted[0][2])

    def test_owner_decision_recorded_by_decide_is_not_reposted(self):
        body = decisions.decision_comment("owner", "scope_change", "使用者在 #7 同意", "允許", "2026-12-05")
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
