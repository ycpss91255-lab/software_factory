import json
import re
import unittest

from test_gates import G, pr
from test_policy_record import NEW, check, decision
from test_pr_read_all import Pull
import lead_io
import lead_run


ISSUE = "https://github.com/example/project/issues/7"
HANDOFF = ISSUE + "#issuecomment-101"
REPORT = ISSUE + "#issuecomment-102"
REASON = f"缺少測試環境（{ISSUE}）"


def comment(url, minute, body, author="lead"):
    return dict(url=url, createdAt=f"2027-01-01T00:{minute:02}:00Z", body=body, author=author)


def handoff(url=HANDOFF, minute=1, blockers=(REASON,), decisions=(), report=False):
    block = dict(phase="fix", role="builder", issue=7, pr=8, head_sha=G, status="blocked",
                 next="", task_hash="", blockers=blockers, decisions=decisions)
    if report:
        block.update(phase="report", role="supervisor", pr=None, head_sha="", task_hash="esc-0123456789ab")
    return comment(url, minute, f"結論：等待決定（{ISSUE}）\n\n```json\n{json.dumps(block)}\n```")


def ruling(basis=HANDOFF, minute=3, author="lead", role="coordinator", kind="approve"):
    return comment(ISSUE + "#issuecomment-103", minute,
                   f"結論：改用本機環境\n\n{role} 決定（2027-01-01）\n\n決定：改用本機環境\n"
                   f"類型：{kind}\n依據：{basis}\n驗收條件：不變\n\n[decision:{role}-0123456789]", author)


class SnapshotPull(Pull):
    def gh(self, *args):
        for key in ("comments", "reviews"):
            if "graphql" in args and key in str(args) and not re.search(r"\burl\b", " ".join(args)):
                for row in self.rows[key]:
                    row.pop("url", None)
        return super().gh(*args)


class BlockersDecidedTest(unittest.TestCase):
    def test_later_decision_from_github_snapshots(self):
        link = "https://github.com/o/r/pull/8#issuecomment-101"
        pull = SnapshotPull(1)
        pull.rows["comments"] = [dict(handoff(link), author={"login": "lead"})]
        pull.totals["comments"] = 1
        comments = lead_run.fetch_snapshot(pull, "o/r", 8)["comments"]
        record = dict(ruling(link), author={"login": "lead"})
        data = json.dumps(dict(body="", comments=[record]))
        io = lead_io.LeadIO("o/r", "lead", run=lambda cmd, env: (0, data if "issue" in cmd else "lead"))
        records = io.issue_comment_records(7, fresh=True)
        with self.subTest(field="url"):
            self.assertEqual(comments[0].get("url"), link)
        with self.subTest(field="createdAt"):
            self.assertEqual(records[0].get("createdAt"), record["createdAt"])
        check(self.snapshot(*records, comments=comments), 0)

    def github_snapshot(self, key, row, *records):
        pull = SnapshotPull(1)
        pull.rows[key] = [dict(row, author={"login": row["author"]})]
        pull.totals[key] = 1
        comments = lead_run.fetch_snapshot(pull, "o/r", 8)["comments"]
        data = json.dumps(dict(body="", comments=[dict(r, author={"login": r["author"]}) for r in records]))
        io = lead_io.LeadIO("o/r", "lead", run=lambda cmd, env: (0, data if "issue" in cmd else "lead"))
        return self.snapshot(*io.issue_comment_records(7, fresh=True), comments=comments)

    def test_decision_on_report_from_github_snapshots(self):
        items = [REASON, f"缺少測試資料（{ISSUE}）"]
        stop = handoff("https://github.com/o/r/pull/8#issuecomment-101", blockers=items)
        wrapped = f"builder 無法完成：{items[0]}；{items[1]}（needs_decision=none）（{ISSUE}）"
        report = handoff(REPORT, 2, [wrapped], report=True)
        check(self.github_snapshot("comments", stop, report, ruling(REPORT)), 0)

    def test_decision_on_review_from_github_snapshots(self):
        link = "https://github.com/o/r/pull/8#pullrequestreview-101"
        row = handoff(link)
        row["submittedAt"] = row.pop("createdAt")
        row["body"] = row["body"].replace('"fix"', '"review"').replace('"builder"', '"reviewer"')
        snapshot = self.github_snapshot("reviews", row, ruling(link))
        with self.subTest(field="url"):
            self.assertEqual(snapshot["comments"][0].get("url"), link)
        check(snapshot, 0)

    def snapshot(self, *records, comments=None):
        return dict(pr(comments=comments or [handoff()]), createdAt=NEW, number=8, head_sha=G,
                    issue_decisions=list(records))

    def test_missing_snapshot_field_named_by_gate(self):
        for source, field, label in (
            ("comments", "url", r"(?i)url|網址|連結"),
            ("comments", "createdAt", r"createdAt|時間"),
            ("issue_decisions", "createdAt", r"createdAt|時間"),
        ):
            with self.subTest(source=source, field=field):
                snapshot = self.snapshot(ruling())
                del snapshot[source][0][field]
                output = check(snapshot, 1)
                detail = next(line for line in output.splitlines() if "decision_records" in line)
                self.assertIn("builder blockers[0]", detail)
                self.assertRegex(detail, label)

    def test_present_snapshot_field_not_reported_missing(self):
        link, time = r"(?i)url|網址|連結", r"createdAt|時間"
        for case, records, source, field, absent in (
            ("no decision", [], None, None, (link, time)),
            ("no url", [ruling()], "comments", "url", (time,)),
            ("no handoff time", [ruling()], "comments", "createdAt", (link,)),
            ("no decision time", [ruling()], "issue_decisions", "createdAt", (link,)),
        ):
            snapshot = self.snapshot(*records)
            if source:
                del snapshot[source][0][field]
            output = check(snapshot, 1)
            detail = next(line for line in output.splitlines() if "decision_records" in line)
            for label in absent:
                with self.subTest(case=case, label=label):
                    self.assertNotRegex(detail, label)

    def test_later_decision_cites_handoff(self):
        check(self.snapshot(ruling()), 0)

    def test_owner_return_cites_report_covering_both_blockers(self):
        items = [REASON, f"缺少測試資料（{ISSUE}）"]
        report = handoff(REPORT, 2, items, report=True)
        record = ruling(REPORT, author="owner", role="owner", kind="return")
        check(self.snapshot(report, record, comments=[handoff(blockers=items)]), 0)

    def test_decision_cites_lead_report_wrapping_blockers(self):
        items = [REASON, f"缺少測試資料（{ISSUE}）"]
        wrapped = (f"builder 無法完成：{items[0]}，解法是改用本機環境；{items[1]}"
                   f"（needs_decision=none）（{ISSUE}）")
        report = handoff(REPORT, 2, [wrapped], report=True)
        check(self.snapshot(report, ruling(REPORT), comments=[handoff(blockers=items)]), 0)

    def test_decision_cites_handoff_on_pull_request(self):
        link = "https://github.com/example/project/pull/8#issuecomment-101"
        check(self.snapshot(ruling(link), comments=[handoff(link)]), 0)

    def test_report_decision_requires_handoff_url(self):
        snapshot = self.snapshot(handoff(REPORT, 2, report=True), ruling(REPORT))
        del snapshot["comments"][0]["url"]
        output = check(snapshot, 1)
        detail = next(line for line in output.splitlines() if "decision_records" in line)
        self.assertIn("builder blockers[0]", detail)
        self.assertRegex(detail, r"(?i)url|網址|連結")

    def test_later_decision_on_old_report_cannot_clear_repeated_blocker(self):
        report = handoff(REPORT, 2, report=True)
        repeated = handoff(ISSUE + "#issuecomment-104", 4)
        snapshot = self.snapshot(report, ruling(REPORT, minute=5), comments=[handoff(), repeated])
        self.assertIn("builder blockers[0]", check(snapshot, 1))

    def test_report_without_time_cannot_clear_blocker(self):
        report = handoff(REPORT, 2, report=True)
        del report["createdAt"]
        output = check(self.snapshot(report, ruling(REPORT)), 1)
        detail = next(line for line in output.splitlines() if "decision_records" in line)
        self.assertIn("builder blockers[0]", detail)
        self.assertRegex(detail, r"createdAt|時間")

    def test_decision_on_new_report_clears_repeated_blocker(self):
        link = ISSUE + "#issuecomment-105"
        repeated = handoff(ISSUE + "#issuecomment-104", 4)
        snapshot = self.snapshot(handoff(REPORT, 2, report=True), handoff(link, 5, report=True),
                                 ruling(link, minute=6), comments=[handoff(), repeated])
        check(snapshot, 0)

    def test_report_clears_only_listed_blockers(self):
        items = [REASON, f"缺少測試資料（{ISSUE}）"]
        report = handoff(REPORT, 2, report=True)
        output = check(self.snapshot(report, ruling(REPORT), comments=[handoff(blockers=items)]), 1)
        self.assertIn("builder blockers[1]", output)
        self.assertNotIn("builder blockers[0]", output)

    def test_report_negating_blocker_cannot_clear_it(self):
        report = handoff(REPORT, 2, [f"缺少憑證，並非{REASON}"], report=True)
        self.assertIn("builder blockers[0]", check(self.snapshot(report, ruling(REPORT)), 1))

    def test_lead_report_excluding_blocker_cannot_clear_it(self):
        wrapped = f"builder 無法完成：缺少憑證，已排除{REASON}（needs_decision=none）（{ISSUE}）"
        report = handoff(REPORT, 2, [wrapped], report=True)
        self.assertIn("builder blockers[0]", check(self.snapshot(report, ruling(REPORT)), 1))

    def test_decision_cites_report_in_lead_formats(self):
        several = f"缺少測試環境；缺少測試資料（{ISSUE}）"
        for case, item, text in (
            ("more basis", REASON, f"builder 無法完成：{REASON} 、herdr-tracks/gates/pr_gates.py:623。解法是改用本機環境。"),
            ("redispatched", REASON, f"builder 依決定 coordinator-0123456789 重新派工後仍無法完成：{REASON}"),
            ("separator inside", several, f"builder 無法完成：{several}"),
        ):
            with self.subTest(case=case):
                report = handoff(REPORT, 2, [f"{text}（needs_decision=none）（{ISSUE}）"], report=True)
                check(self.snapshot(report, ruling(REPORT), comments=[handoff(blockers=[item])]), 0)

    def test_untrusted_report_cannot_clear_blocker(self):
        report = dict(handoff(REPORT, 2, report=True), author="guest")
        self.assertIn("builder blockers[0]", check(self.snapshot(report, ruling(REPORT)), 1))

    def test_report_without_url_named_by_gate(self):
        report = handoff(REPORT, 2, report=True)
        del report["url"]
        output = check(self.snapshot(report, ruling(REPORT)), 1)
        detail = next(line for line in output.splitlines() if "decision_records" in line)
        self.assertIn("builder blockers[0]", detail)
        self.assertRegex(detail, r"(?i)url|網址|連結")

    def test_unresolved_blockers(self):
        unrelated = handoff(REPORT, 2, [f"缺少其他資料（{ISSUE}）"], report=True)
        newer = handoff(ISSUE + "#issuecomment-104", 4, [f"缺少新權限（{ISSUE}）"])
        report = handoff(REPORT, 2, report=True)
        repeated = handoff(ISSUE + "#issuecomment-104", 4)
        for case, snapshot in (
            ("missing", self.snapshot()),
            ("early", self.snapshot(ruling(minute=0))),
            ("same time", self.snapshot(ruling(minute=1))),
            ("guest", self.snapshot(ruling(author="guest"))),
            ("lead", self.snapshot(ruling(role="lead"))),
            ("skip", self.snapshot(ruling(kind="skip"))),
            ("other issue", self.snapshot(ruling(HANDOFF.replace("/7#", "/9#")))),
            ("other comment", self.snapshot(ruling(HANDOFF + "0"))),
            ("other report", self.snapshot(unrelated, ruling(REPORT))),
            ("new blocker", self.snapshot(ruling(), comments=[handoff(), newer])),
            ("reject", self.snapshot(ruling(kind="reject"))),
            ("owner skip", self.snapshot(ruling(author="owner", role="owner", kind="skip"))),
            ("issue only", self.snapshot(ruling(ISSUE))),
            ("new blocker after report", self.snapshot(report, ruling(REPORT), comments=[handoff(), newer])),
            ("repeated after report", self.snapshot(report, ruling(REPORT), comments=[handoff(), repeated])),
        ):
            with self.subTest(case=case):
                self.assertIn("builder blockers[0]", check(snapshot, 1))

    def test_decisions_still_require_matching_text(self):
        block = handoff(decisions=[f"批准安裝相依（{ISSUE}）"])
        self.assertIn("builder decisions[0]", check(self.snapshot(ruling(), comments=[block]), 1))

    def test_legacy_match_without_link(self):
        check(self.snapshot(decision("b1", "缺少測試環境")), 0)
