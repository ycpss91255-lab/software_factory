import json
import unittest

from test_gates import F, G, REFACTOR_MSG, commit, pr
from test_policy_record import NEW, OLD, check, decision


class HandoffRecordsTest(unittest.TestCase):
    def test_only_current_review_and_test_blockers_stop_resubmission(self):
        url = "https://example.org/issues/7"

        def report(role, phase, head, blockers):
            block = dict(phase=phase, role=role, issue=7, pr=8, head_sha=head,
                         status="blocked" if blockers else "ok", next="", task_hash="",
                         blockers=blockers, decisions=[])
            return dict(author="lead", body=f"結論：交接見 {url}\n\n```json\n{json.dumps(block)}\n```")

        snapshot = dict(pr(), createdAt=NEW, number=8, head_sha=F)
        snapshot["commits"].append(commit("refactor(x): （REFACTOR）整理（#7）", None, F, REFACTOR_MSG))
        snapshot["body"] = snapshot["body"].replace("\n\n## Test seams", f"\n| 整理 | {F} | |\n\n## Test seams")
        fixed = report("builder", "fix", F, [])
        for role, phase in (("reviewer", "review"), ("tester", "test")):
            with self.subTest(role=role):
                blockers = [f"blocker 輸入錯誤 {url}"]
                current = report(role, phase, F, blockers)
                check(dict(snapshot, comments=[fixed, current, decision("b1", "blocker 輸入錯誤")]), 0)
                check(dict(snapshot, comments=[fixed, current]), 1)
                check(dict(snapshot, comments=[report(role, phase, G, blockers), fixed]), 0)

    def test_resume_review_defers_pending_blockers_only_for_active_head(self):
        url = "https://example.org/issues/7"
        active = f'review_in_progress_head = "{G}"\n'
        for role, phase in (("reviewer", "review"), ("tester", "test")):
            with self.subTest(role=role):
                block = dict(phase=phase, role=role, issue=7, pr=8, head_sha=G, status="blocked",
                             next="", task_hash="", blockers=[f"blocker 輸入錯誤 {url}"], decisions=[])
                handoff = dict(author="lead", body=f"結論：交接見 {url}\n\n```json\n{json.dumps(block)}\n```")
                snapshot = dict(pr(comments=[handoff]), createdAt=NEW, number=8, head_sha=G)
                check(snapshot, 1, extra_config=f'review_in_progress_head = "{F}"')
                check(snapshot, 1, extra_config=active + "merging = true")
                check(snapshot, 0, extra_config=active)

    def test_active_review_accepts_abbreviated_handoff_head(self):
        url = "https://example.org/issues/7"
        block = dict(phase="review", role="reviewer", issue=7, pr=8, head_sha=G[:7], status="blocked",
                     next="", task_hash="", blockers=[f"blocker 輸入錯誤 {url}"], decisions=[])
        handoff = dict(author="lead", body=f"結論：交接見 {url}\n\n```json\n{json.dumps(block)}\n```")
        snapshot = dict(pr(comments=[handoff]), createdAt=NEW, number=8, head_sha=G)
        check(dict(snapshot, comments=[handoff, decision("b1", "blocker 輸入錯誤")]), 0)
        check(snapshot, 0, extra_config=f'review_in_progress_head = "{G}"')

    def test_active_review_does_not_waive_other_records(self):
        url = "https://example.org/issues/7"
        active = f'review_in_progress_head = "{G}"'
        policy = dict(path="herdr-tracks/policy.default.toml", additions=1, deletions=1)
        for role, phase, field, text, change, missing in (
            ("reviewer", "review", "decisions", "批准安裝相依", None, "reviewer decisions[0]"),
            ("builder", "fix", "blockers", "缺少測試環境", None, "builder blockers[0]"),
            ("reviewer", "review", None, "同意修改政策檔 policy.default.toml", policy, "policy.default.toml"),
        ):
            with self.subTest(missing=missing):
                block = dict(phase=phase, role=role, issue=7, pr=8, head_sha=G, next="", task_hash="",
                             status="blocked" if field == "blockers" else "ok", blockers=[], decisions=[])
                if field:
                    block[field] = [f"{text} {url}"]
                handoff = dict(author="lead", body=f"結論：交接見 {url}\n\n```json\n{json.dumps(block)}\n```")
                snapshot = dict(pr(), createdAt=NEW, number=8, head_sha=G)
                if change:
                    snapshot["files"].append(change)
                    snapshot["commits"][-1]["files"].append(change)
                check(dict(snapshot, comments=[handoff, decision("a1", text)]), 0, extra_config=active)
                output = check(dict(snapshot, comments=[handoff]), 1, extra_config=active)
                failed = [line for line in output.splitlines() if line.startswith("✗")]
                self.assertEqual(len(failed), 1, output)
                self.assertIn("decision_records", failed[0])
                self.assertIn(missing, failed[0])

    def test_new_head_does_not_waive_other_records(self):
        url = "https://example.org/issues/7"
        snapshot = dict(pr(), createdAt=NEW, number=8, head_sha=F)
        snapshot["commits"].append(commit("refactor(x): （REFACTOR）整理（#7）", None, F, REFACTOR_MSG))
        snapshot["body"] = snapshot["body"].replace("\n\n## Test seams", f"\n| 整理 | {F} | |\n\n## Test seams")
        for name, role, phase, head, field, text in (
            ("approval before new push", "builder", "fix", G, "decisions", "批准安裝相依"),
            ("current head abbreviated", "reviewer", "review", F[:7], "blockers", "blocker 輸入錯誤"),
        ):
            with self.subTest(name=name):
                block = dict(phase=phase, role=role, issue=7, pr=8, head_sha=head, status="ok", next="",
                             task_hash="", blockers=[], decisions=[])
                block[field] = [f"{text} {url}"]
                handoff = dict(author="lead", body=f"結論：交接見 {url}\n\n```json\n{json.dumps(block)}\n```")
                check(dict(snapshot, comments=[handoff, decision("a1", text)]), 0)
                check(dict(snapshot, comments=[handoff]), 1)

    def test_return_decision_with_target_counts_as_record(self):
        url = "https://example.org/issues/7"
        block = dict(phase="fix", role="builder", issue=7, pr=8, head_sha=G, status="ok", next="",
                     task_hash="", blockers=[], decisions=[f"退回修正輸入檢查 {url}"])
        handoff = dict(author="lead", body=f"結論：交接見 {url}\n\n```json\n{json.dumps(block)}\n```")
        record = (f"結論：退回修正輸入檢查\n\ncoordinator 決定（2026-12-31）\n\n決定：退回修正輸入檢查\n"
                  f"類型：return\n依據：{url}\n驗收條件：不變\n\n[decision:coordinator-0123456789]\n")
        snapshot = dict(pr(), createdAt=NEW)
        check(dict(snapshot, comments=[handoff]), 1)
        for name, target in (("no target", ""), ("no open pr", "退回對象：尚無開啟的 PR\n"),
                             ("open pr", f"退回對象：PR #8 @ {G}\n")):
            with self.subTest(name=name):
                check(dict(snapshot, comments=[handoff, dict(author="lead", body=record + target)]), 0)

    def test_each_item_requires_its_own_record(self):
        url = "https://example.org/issues/7"
        items = [("b1", "return", "blocker 輸入錯誤"),
                 ("s1", "skip", "例外跳過驗收"),
                 ("a1", "approve", "批准安裝相依")]
        records = [decision(key, summary) for key, _, summary in items]
        for index, (key, kind, summary) in enumerate(items):
            entry = f"{summary} {url}"
            block = dict(phase="review", role="supervisor", issue=7, pr=8, head_sha=G,
                         status="blocked" if index == 0 else "ok", next="", task_hash="",
                         blockers=[entry] if index == 0 else [],
                         decisions=[] if index == 0 else [
                             dict(id=key, kind=kind, by="admin", summary=entry)])
            body = f"結論：審查結果見 {url}\n\n```json\n{json.dumps(block, ensure_ascii=False)}\n```"
            handoff = dict(author="lead", body=body)
            snapshot = dict(pr(), createdAt=NEW)
            with self.subTest(kind=kind):
                check(dict(snapshot, comments=[handoff, records[index]]), 0)
                for extra in ([], [records[(index + 1) % 3]]):
                    with self.subTest(unrelated=bool(extra)):
                        check(dict(snapshot, comments=[handoff, *extra]), 1)

    def test_record_requirement_cannot_be_bypassed(self):
        url = "https://example.org/issues/7"
        record = decision("a1", "批准安裝相依")
        text = f"批准安裝相依 {url}"
        entry = dict(id="a1", kind="approve", by="admin", summary=text)
        proposed = dict(record, body=record["body"].replace("owner 決定", "builder 決定"))

        def handoff(decisions):
            block = dict(phase="review", role="supervisor", issue=7, pr=8, head_sha=G, status="ok",
                         next="", task_hash="", blockers=[], decisions=decisions)
            return dict(author="lead", body=(
                f"結論：審查結果見 {url}\n\n```json\n{json.dumps(block, ensure_ascii=False)}\n```"))

        snapshot = dict(pr(), createdAt=NEW)
        check(dict(snapshot, comments=[handoff([])]), 0)
        check(dict(snapshot, comments=[handoff([text]), handoff([])]), 0)
        check(dict(snapshot, createdAt=OLD, comments=[handoff([text])]), 0)
        for name, item, comments in (
            ("string", text, []),
            ("string unrelated", text, [decision("s1", "例外跳過驗收")]),
            ("untrusted", entry, [dict(record, author="guest")]),
            ("unauthorized", dict(entry, by="builder"), [proposed]),
        ):
            with self.subTest(name=name):
                good = entry if isinstance(item, dict) else item
                check(dict(snapshot, comments=[handoff([good]), record]), 0)
                check(dict(snapshot, comments=[handoff([item]), *comments]), 1)
