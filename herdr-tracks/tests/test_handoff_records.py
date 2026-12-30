import json
import unittest

from test_gates import G, pr
from test_policy_record import check, decision


class HandoffRecordsTest(unittest.TestCase):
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
                             dict(id=key, kind=kind, by="owner", summary=entry)])
            body = f"結論：審查結果見 {url}\n\n```json\n{json.dumps(block, ensure_ascii=False)}\n```"
            handoff = dict(author="lead", body=body)
            snapshot = dict(pr(), createdAt="2026-12-31T12:00:00Z")
            with self.subTest(kind=kind):
                check(dict(snapshot, comments=[handoff, records[index]]), 0)
                for extra in ([], [records[(index + 1) % 3]]):
                    with self.subTest(unrelated=bool(extra)):
                        check(dict(snapshot, comments=[handoff, *extra]), 1)
