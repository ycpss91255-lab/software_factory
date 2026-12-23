import unittest

import _paths  # noqa: F401
from test_lead_run import GOOD_ISSUE
from test_red_by_tester_chain import names, val
from test_team_fills_sections import EXAMPLE, ROOT, SEAM, verify
import report


class ResearchDispatchTest(unittest.TestCase):
    def test_research_blockers_route_to_coordinator(self):
        for reason in ("無法重現空值錯誤", "根因屬於 #999", "介面需要改變本 issue 的範圍"):
            with self.subTest(reason=reason):
                result, drive, _ = verify(GOOD_ISSUE + ROOT, reason, "blocked_real")
                self.assertEqual(len(drive.calls), 1)
                self.assertIn("research", names(drive)[0])
                self.assertIn(reason, result.get("blocker", ""))
                kind = result.get("reason")
                self.assertEqual((kind, report.label_for({"kind": kind})),
                                 ("coordinator_decision", "needs-coordinator"))

    def test_research_and_checklist_gaps_are_both_filled_before_writer(self):
        body = GOOD_ISSUE.replace("- [ ] demo 可用", "- 匯出後保留欄名\n- 空值不中斷匯出") + ROOT
        result, drive, io = verify(body, EXAMPLE)
        order = names(drive)
        self.assertIn("research", order[0])
        self.assertTrue(any("test-writer" in name for name in order), (order, result))
        self.assertNotIn("decision", result)
        posted = "\n".join(record["body"] for record in io.records)
        self.assertIn(EXAMPLE.strip(), posted)
        for item in ("匯出後保留欄名", "空值不中斷匯出"):
            self.assertRegex(posted, r"(?m)^\s*[-*]\s+\[ \]\s+" + item)

    def test_researcher_uses_own_account_and_slot(self):
        _, drive, _ = verify(GOOD_ISSUE + ROOT, EXAMPLE)
        calls = [call for call in drive.calls if "research" in val(call, "--name")]
        self.assertTrue(calls, "未派研究員")
        self.assertEqual(val(calls[0], "--gh-user"), "res-acct")
        self.assertEqual(val(calls[0], "--role"), "researcher")
        self.assertIn("--research", calls[0])

    def test_research_duty_goes_beyond_shared_rules(self):
        _, control, _ = verify(GOOD_ISSUE + ROOT + EXAMPLE, "")
        shared = set(control.tasks[names(control)[0]][0].splitlines())
        _, drive, _ = verify(GOOD_ISSUE.replace(SEAM, ""), ROOT + EXAMPLE + SEAM)
        tasks = [items[0] for name, items in drive.tasks.items() if "research" in name]
        self.assertTrue(tasks, "缺少研究任務")
        duty = "\n".join(line for line in tasks[0].splitlines() if line not in shared)
        for term in ("Root cause", "最小範例", "Test seams", "檔案:行號", "輸出", "介面：", "抓得到：", "抓不到："):
            self.assertIn(term, duty)
        self.assertRegex(duty, r"實際執行|實跑|實際跑")

    def test_invalid_seam_supplement_stops_before_writer(self):
        for seam in ("- 介面：介面X.py｜抓得到：A", "- 介面：tests/test_demo.py｜抓得到：A｜抓不到：B"):
            with self.subTest(seam=seam):
                body = (GOOD_ISSUE + ROOT + EXAMPLE).replace(SEAM, "")
                result, drive, _ = verify(body, "## Test seams\n" + seam + "\n")
                self.assertTrue(drive.calls, "未派研究員")
                self.assertTrue(all("research" in name for name in names(drive)), names(drive))
                self.assertTrue(result.get("blocker") or result.get("decision"), result)

    def test_all_missing_sections_are_filled_before_writer(self):
        result, drive, io = verify(GOOD_ISSUE.replace(SEAM, ""), ROOT + EXAMPLE + SEAM)
        self.assertNotIn("decision", result)
        order = names(drive)
        self.assertIn("research", order[0])
        self.assertTrue(any("test-writer" in name for name in order), order)
        posted = "\n".join(record["body"] for record in io.records)
        for section in (ROOT, EXAMPLE, SEAM):
            self.assertIn(section.strip(), posted)

    def test_foreign_cause_or_scope_change_escalates_after_research(self):
        for reason in ("根因屬於 #999", "介面需要改變本 issue 的範圍"):
            with self.subTest(reason=reason):
                result, drive, _ = verify(GOOD_ISSUE + EXAMPLE, reason, "blocked_real")
                self.assertTrue(drive.calls, "未派研究員")
                self.assertTrue(all("research" in name for name in names(drive)), names(drive))
                self.assertIn(reason, result.get("blocker") or result.get("decision", {}).get("question", ""))


if __name__ == "__main__":
    unittest.main()
