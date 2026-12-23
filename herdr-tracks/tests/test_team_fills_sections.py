import json
import re
import unittest
from unittest.mock import patch

import _paths
import lead_io
import lead_run
from test_issue_supplement import CommentIO
from test_lead_run import GOOD_ISSUE, make, ok
from test_red_by_tester_chain import CHAIN, chain_drive, names

ROOT = "## Root cause\n`demo.py:17` 忽略空值。\n"
EXAMPLE = "## 最小範例\n```\n$ python3 demo.py\n空值錯誤\n```\n"
SEAM = "## Test seams\n- 介面：介面X.py｜抓得到：A｜抓不到：B\n"
TEAM = dict(CHAIN, accounts=dict(CHAIN["accounts"], researcher="res-acct"))


class Issue(CommentIO):
    def comment(self, issue, body):
        self.records.append({"author": "lead-acct", "body": body})
        return super().comment(issue, body)


def verify(body, summary, status="done", branch="fix"):
    io = Issue(body, [])
    drive = chain_drive()
    drive.on("research", ok(dict(status=status, summary=summary, blockers=[] if status == "done" else [summary],
                                 approvals=[])))
    runner, _, _ = make(_paths.tmpdir(), resolved=TEAM, branch_type=branch, io=io, drive=drive)
    return runner.verify(7), drive, io


class TeamSectionsTest(unittest.TestCase):
    def test_resume_wording_retry_after_timeout(self):
        tmp = _paths.tmpdir()
        io = Issue(GOOD_ISSUE + EXAMPLE, [])
        drive = chain_drive()
        bad = ok(dict(status="done", summary=ROOT.replace("忽略", "可能忽略"), blockers=[], approvals=[]))
        drive.on("research", bad, (5, {"status": "running"}), bad)
        options = dict(resolved=TEAM, branch_type="fix", io=io, drive=drive)
        runner, _, _ = make(tmp, **options)
        with self.assertRaises(lead_run.Waiting) as wait:
            runner.verify(7)
        self.assertEqual(wait.exception.reason, "running")
        researcher, retry = names(drive)
        self.assertEqual(researcher, retry)
        first, correction = drive.tasks[researcher]
        self.assertNotEqual(first, correction)
        self.assertIn("可能", correction)
        resumed, _, _ = make(tmp, **options)
        result = resumed.verify(7)
        self.assertEqual(names(drive), [researcher] * 3)
        self.assertEqual(drive.tasks[researcher][-1], correction)
        self.assertFalse(io.records)
        self.assertEqual(result.get("reason"), "coordinator_decision")
        self.assertIn("可能", result["blocker"])

    def test_exception_marker_covers_one_list_item(self):
        for item in ("- 可能忽略空值\n  未驗證", "- 未驗證\n  可能忽略空值"):
            with self.subTest(item=item):
                answer = ROOT + item + "\n"
                result, drive, io, researchers = self.verify_replies(GOOD_ISSUE + EXAMPLE, answer)
                self.assertEqual(len(researchers), 1)
                self.assertIn("test-writer", names(drive)[1])
                self.assertIn(item, io.records[0]["body"])
        answer = ROOT + "- 未驗證\n- 可能忽略空值\n"
        result, drive, io, researchers = self.verify_replies(GOOD_ISSUE + EXAMPLE, answer)
        self.assertEqual(len(researchers), 2)
        self.assertEqual(names(drive), researchers)
        self.assertFalse(io.records)
        self.assertEqual(result.get("reason"), "coordinator_decision")

    def test_fenced_research_prose_requires_correction(self):
        fence = "```\n可能忽略空值\n```\n"
        cases = (
            ("Root cause", ROOT, ROOT + EXAMPLE.split("\n", 1)[1].replace("空值錯誤", "可能")),
            ("Test seams", SEAM, SEAM + fence),
            ("最小範例", EXAMPLE, EXAMPLE + fence),
            ("最小範例", EXAMPLE, EXAMPLE.replace("$ python3", "可能忽略空值\n$ python3")),
        )
        for title, section, answer in cases:
            with self.subTest(answer=answer):
                body = (GOOD_ISSUE + ROOT + EXAMPLE).replace(section, "")
                result, drive, io, researchers = self.verify_replies(body, answer)
                self.assertEqual(len(researchers), 2)
                self.assertEqual(names(drive), [researchers[0]] * 2)
                first, retry = drive.tasks[researchers[0]]
                feedback = "\n".join(line for line in retry.splitlines() if line not in first.splitlines())
                for text in (title, "可能"):
                    self.assertIn(text, feedback)
                    self.assertIn(text, result["blocker"])
                self.assertRegex(feedback, r"第\s*\d+\s*行")
                self.assertEqual(result.get("reason"), "coordinator_decision")
                self.assertFalse(io.records)

    def test_supplement_source_checks_before_dispatch(self):
        for word in ("可能", "謝謝"):
            with self.subTest(source="驗收標準", word=word):
                body = GOOD_ISSUE.replace("- [ ] demo 可用", f"- 顯示{word}")
                result, drive, io = verify(body, "", branch="feat")
                self.assert_section_bytes(io, f"## 驗收標準\n- [ ] 顯示{word}\n\n")
                self.assertTrue(any("test-writer" in name for name in names(drive)), result)

            with self.subTest(source="最小範例", word=word):
                example = EXAMPLE.replace("空值錯誤", word)
                result, drive, io = verify(GOOD_ISSUE + ROOT, example)
                self.assertIn(example.strip(), io.records[0]["body"])
                self.assertTrue(any("test-writer" in name for name in names(drive)), result)

            with self.subTest(source="Root cause", word=word):
                summary = ROOT.replace("忽略", word + "忽略")
                result, drive, io = verify(GOOD_ISSUE + EXAMPLE, summary)
                self.assertFalse(io.records)
                self.assertEqual(result.get("reason"), "coordinator_decision", result)
                self.assertEqual(len(drive.calls), 2)
                self.assertIn("research", names(drive)[0])
                self.assertEqual(names(drive)[0], names(drive)[1])
                retry = drive.tasks[names(drive)[-1]][-1]
                self.assertIn(word, retry)
                self.assertIn("Root cause", retry)
                self.assertIn(word, result["blocker"])

        with self.subTest(source="原文含個資"):
            address = "demo@" + "example.org"
            body = GOOD_ISSUE.replace("- [ ] demo 可用", "- " + address)
            result, drive, io = verify(body, "", branch="feat")
            self.assertFalse(io.records)
            self.assertFalse(drive.calls)
            self.assertEqual(result.get("reason"), "coordinator_decision", result)
            self.assertRegex(result["blocker"], "個資|隱私|信箱")

    def test_reject_altered_quote_before_comment(self):
        source = GOOD_ISSUE.replace("- [ ] demo 可用", "- demo 可用")
        io = Issue(source, [])
        body = "結論：補充驗收標準。依據：https://github.com/o/r/issues/7\n\n## 驗收標準\n- [ ] demo 停用\n\n"
        with self.assertRaisesRegex(ValueError, "引用|原文|來源|不符|不一致"):
            lead_io.send_generated(io, 7, body, source=(source, ["驗收標準"]))
        self.assertFalse(io.records)

    def github_client(self):
        requests = []

        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["auth", "token"]:
                return 0, "fake-token"
            if cmd[1:3] == ["api", "user"]:
                return 0, "lead-acct"
            requests.append((cmd[1:3], stdin))
            return 0, "https://github.com/o/r/issues/7"

        return lead_io.LeadIO("o/r", "lead-acct", run=forge, sleep=lambda _: None), requests

    def test_only_matching_quote_reaches_github(self):
        source = GOOD_ISSUE.replace("- [ ] demo 可用", "- demo 可用")
        opening = "結論：補充驗收標準。依據：https://github.com/o/r/issues/7\n\n"
        matching = opening + "## 驗收標準\n- [ ] demo 可用\n\n"
        client, requests = self.github_client()
        with self.assertRaisesRegex(ValueError, "引用|原文|來源|不符|不一致"):
            lead_io.send_generated(client, 7, matching.replace("可用", "停用"), source=(source, ["驗收標準"]))
        self.assertEqual(requests, [])
        lead_io.send_generated(client, 7, matching, source=(source, ["驗收標準"]))
        self.assertEqual(requests, [(["issue", "comment"], matching)])

    def test_fenced_research_prose_never_reaches_github(self):
        opening = "結論：補充缺漏段落。依據：https://github.com/o/r/issues/7\n\n"
        for word in ("可能", "謝謝"):
            output = EXAMPLE.replace("空值錯誤", word)
            with self.subTest(allowed=output):
                client, requests = self.github_client()
                lead_io.send_generated(client, 7, opening + output, source=(GOOD_ISSUE, []))
                self.assertEqual(requests, [(["issue", "comment"], opening + output)])
            fence = f"```\n{word}忽略空值\n```\n"
            for section in (ROOT + fence,
                            ROOT + output.split("\n", 1)[1],
                            SEAM + fence,
                            EXAMPLE + fence,
                            EXAMPLE.replace("$ python3", f"{word}忽略空值\n$ python3")):
                with self.subTest(rejected=section):
                    client, requests = self.github_client()
                    with self.assertRaisesRegex(ValueError, word):
                        lead_io.send_generated(client, 7, opening + section, source=(GOOD_ISSUE, []))
                    self.assertEqual(requests, [])

    def verify_replies(self, body, *summaries):
        io = Issue(body, [])
        drive = chain_drive()
        drive.on("research", *(ok(dict(status="done", summary=summary, blockers=[], approvals=[]))
                               for summary in summaries))
        runner, _, _ = make(_paths.tmpdir(), resolved=TEAM, branch_type="fix", io=io, drive=drive)
        result = runner.verify(7)
        researchers = [name for name in names(drive) if "research" in name]
        return result, drive, io, researchers

    def test_corrected_research_wording_is_posted(self):
        full = GOOD_ISSUE + ROOT + EXAMPLE
        output = "```\n$ python3 demo.py\n空值錯誤\n```\n"
        cases = (("Root cause", ROOT, ROOT.replace("忽略", "可能忽略"), ROOT + output),
                 ("最小範例", EXAMPLE, EXAMPLE + "謝謝協助。\n", EXAMPLE),
                 ("Test seams", SEAM, SEAM.replace("抓得到：A", "抓得到：可能A"), SEAM))
        for title, section, rejected, corrected in cases:
            with self.subTest(title=title):
                word = "謝謝" if title == "最小範例" else "可能"
                result, drive, io, researchers = self.verify_replies(full.replace(section, ""), rejected, corrected)
                self.assertEqual(len(researchers), 2, result)
                self.assertEqual(len(set(researchers)), 1)
                first, retry = drive.tasks[researchers[0]]
                feedback = "\n".join(line for line in retry.splitlines() if line not in first.splitlines())
                self.assertIn(word, feedback)
                self.assertIn(title, feedback)
                posted = [row["body"] for row in io.records if f"## {title}" in row["body"]]
                self.assertEqual(len(posted), 1)
                self.assertIn(corrected.strip(), posted[0])
                self.assertNotIn(rejected.strip(), posted[0])
                self.assertIn("test-writer", names(drive)[2])

    def test_quoted_wording_does_not_exempt_research(self):
        quotes = (("- [ ] demo 可用", "- 顯示可能", "## 驗收標準\n- [ ] 顯示可能\n\n"),
                  ("- 上層：#1\n", "- 上層 #1\n- 備註可能，謝謝\n", "## 相關\n- 上層：#1\n- 備註可能，謝謝\n"))
        for original, quoted, expected in quotes:
            body = GOOD_ISSUE.replace(original, quoted) + EXAMPLE
            with self.subTest(quoted=quoted, research="合格"):
                result, drive, io, researchers = self.verify_replies(body, ROOT)
                self.assertEqual(len(researchers), 1, result)
                self.assertTrue(any(expected.strip() in row["body"] and ROOT.strip() in row["body"]
                                    for row in io.records), result)
                self.assertIn("test-writer", names(drive)[1])
            with self.subTest(quoted=quoted, research="不合格"):
                result, drive, io, researchers = self.verify_replies(body, ROOT.replace("忽略", "可能忽略"))
                self.assertEqual(len(researchers), 2, result)
                self.assertEqual(names(drive), researchers)
                self.assertFalse(io.records)
                self.assertEqual(result.get("reason"), "coordinator_decision", result)
                self.assertIn("Root cause", result.get("blocker", ""))

    def test_rejected_comment_stops_with_reason(self):
        result, drive, io, researchers = self.verify_replies(GOOD_ISSUE + EXAMPLE, ROOT + "- 依據：見上\n")
        self.assertTrue(researchers)
        self.assertEqual(names(drive), researchers)
        self.assertFalse(io.records)
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertIn("根據", result.get("blocker", ""))

    def assert_section_bytes(self, io, expected):
        sections = [section.encode() for row in io.records
                    for section in re.split(r"(?m)(?=^#{2,3} )", row["body"])]
        self.assertIn(expected.encode(), sections)

    def test_missing_section_with_repairable_list_without_researcher(self):
        body = GOOD_ISSUE.replace("## 內容\n新增 demo\n\n", "").replace("- [ ] demo 可用", "- demo 可用")
        io = Issue(body, [])
        runner, drive, _ = make(_paths.tmpdir(), resolved=CHAIN, branch_type="feat", io=io,
                                drive=chain_drive())
        result = runner.verify(7)
        self.assertFalse(drive.calls)
        self.assertFalse(io.records)
        decision = result.get("decision", {})
        self.assertEqual(decision.get("kind"), "scope_change", result)
        self.assertIn("內容", decision.get("question", ""))

    def test_posted_supplement_opens_with_conclusion_and_issue_link(self):
        cases = (("清單", GOOD_ISSUE.replace("- [ ] demo 可用", "- demo 可用"), "", "feat", "## 驗收標準"),
                 ("研究", GOOD_ISSUE + ROOT, EXAMPLE, "fix", "## 最小範例"))
        for name, body, summary, branch, heading in cases:
            with self.subTest(name=name):
                result, drive, io = verify(body, summary, branch=branch)
                self.assertTrue(io.records, result)
                opening, found, _ = io.records[0]["body"].partition(heading)
                self.assertTrue(found)
                self.assertTrue(any("test-writer" in agent for agent in names(drive)), result)
                self.assertRegex(opening, r"\A結論：\S")
                self.assertRegex(opening, r"https://github\.com/o/r/issues/7(?!\d)")

    def test_body_and_queued_comment_share_one_read(self):
        body = GOOD_ISSUE.replace("## 內容\n新增 demo\n\n", "").replace("## 相關\n- 上層：#1\n", "")
        reads = []

        def forge(cmd, env=None, stdin=None):
            if cmd[1:3] == ["auth", "token"]:
                return 0, "fake-token"
            if cmd[1:3] == ["api", "user"]:
                return 0, "lead-acct"
            if cmd[1:3] == ["issue", "view"]:
                reads.append(cmd)
                return 0, json.dumps({"body": body, "labels": [], "comments": []})
            return 1, "error connecting to api.github.com"

        tmp = _paths.tmpdir()
        client = lead_io.LeadIO("o/r", "lead-acct", run=forge, box=tmp, sleep=lambda _: None)
        client.comment(7, "## 相關\n- 上層：#1\n")
        client.invalidate_issue(7)
        runner, drive, _ = make(tmp, resolved=CHAIN, branch_type="feat", drive=chain_drive())
        runner.io = client
        reads.clear()
        result = runner.verify(7)
        self.assertFalse(drive.calls)
        question = result.get("decision", {}).get("question", "")
        self.assertIn("「## 內容」", question, result)
        self.assertNotIn("「## 相關」", question)
        label_read, shared_read = 1, 1
        self.assertLessEqual(len(reads), label_read + shared_read)

    def test_absent_section_is_scope_change_whatever_other_lists_need(self):
        content = GOOD_ISSUE.replace("## 內容\n新增 demo\n\n", "")
        criteria = GOOD_ISSUE.replace("## 驗收標準\n- [ ] demo 可用\n\n", "")
        related = GOOD_ISSUE.replace("## 相關\n- 上層：#1\n", "")
        cases = (("內容", content.replace("上層：#1", "上層 #1")),
                 ("驗收標準", criteria.replace("上層：#1", "上層 #1")),
                 ("相關", related.replace("- [ ] demo 可用", "- demo 可用")),
                 ("內容", content.replace("- [ ] demo 可用", "* demo 可用")),
                 ("內容", content.replace("上層：#1", "上層 #1 或 #2")))
        for title, body in cases:
            with self.subTest(title=title, body=body):
                io = Issue(body, [])
                runner, drive, _ = make(_paths.tmpdir(), resolved=CHAIN, branch_type="feat", io=io,
                                        drive=chain_drive())
                result = runner.verify(7)
                self.assertFalse(drive.calls)
                self.assertFalse(io.records)
                decision = result.get("decision", {})
                self.assertEqual(decision.get("kind"), "scope_change", result)
                self.assertIn(f"「## {title}」", decision.get("question", ""))

    def test_unsupported_lists_stop_without_researcher(self):
        for original, invalid, hint in (("- [ ] demo 可用", "* demo 可用", r"- (?!\[)"),
                                        ("- 上層：#1", "- 上層 #1 或 #2", r"- 上層 #")):
            with self.subTest(invalid=invalid):
                io = Issue(GOOD_ISSUE.replace(original, invalid), [])
                runner, drive, _ = make(_paths.tmpdir(), resolved=CHAIN, branch_type="feat", io=io,
                                        drive=chain_drive())
                result = runner.verify(7)
                self.assertFalse(drive.calls)
                self.assertFalse(io.records)
                self.assertEqual(result.get("reason"), "coordinator_decision", result)
                self.assertRegex(result.get("blocker", ""), hint)

    def test_unsupported_lists_with_repairable_problem_stop_without_researcher(self):
        repairable = (("feat", GOOD_ISSUE.replace("｜抓不到：B", "")),
                      ("fix", GOOD_ISSUE + "## Root cause\n忽略空值。\n" + EXAMPLE))
        for branch, body in repairable:
            for original, invalid, hint in (("- [ ] demo 可用", "* demo 可用", r"- (?!\[)"),
                                            ("- 上層：#1", "- 上層 #1 或 #2", r"- 上層 #")):
                with self.subTest(branch=branch, invalid=invalid):
                    io = Issue(body.replace(original, invalid), [])
                    runner, drive, _ = make(_paths.tmpdir(), resolved=CHAIN, branch_type=branch, io=io,
                                            drive=chain_drive())
                    result = runner.verify(7)
                    self.assertFalse(drive.calls)
                    self.assertFalse(io.records)
                    self.assertEqual(result.get("reason"), "coordinator_decision", result)
                    self.assertRegex(result.get("blocker", ""), hint)

    def test_fullwidth_issue_numbers_stop_before_research(self):
        for related in ("上層 #４２", "上層 #42｜關聯：#９", "上層 #42｜關聯：#9、#１0"):
            with self.subTest(related=related):
                body = GOOD_ISSUE.replace("上層：#1", related)
                self.assert_supplement_stopped(body, r"- 上層 #")

    def test_missing_required_section_stops_before_research(self):
        for title, content in (("驗收標準", "- [ ] demo 可用"), ("內容", "新增 demo"), ("任務目標", "做 demo")):
            with self.subTest(title=title):
                body = GOOD_ISSUE.replace(f"## {title}\n{content}\n\n", "")
                result, drive, io = verify(body, ROOT + EXAMPLE)
                self.assertEqual(names(drive), [])
                self.assertFalse(io.records)
                self.assertEqual(result.get("reason"), "coordinator_decision")
                message = result.get("blocker", "")
                self.assertIn(f"## {title}", message)
                if title == "驗收標準":
                    self.assertIn("- ", message)

    def test_unlisted_problem_stops_before_research(self):
        cases = (
            ("內容空白", GOOD_ISSUE.replace("新增 demo", ""), "「內容」"),
            ("任務目標空白", GOOD_ISSUE.replace("做 demo", ""), "「任務目標」"),
            ("內容只改測試", GOOD_ISSUE.replace("新增 demo", "修改 tests/test_demo.py"), "使用者核准"),
            ("只缺 Test seams 可補", GOOD_ISSUE.replace(SEAM, "").replace("新增 demo", "") + ROOT + EXAMPLE, "「內容」"),
        )
        for name, body, hint in cases:
            with self.subTest(name=name):
                self.assert_supplement_stopped(body, hint)

    def test_criteria_line_whitelist(self):
        cases = (
            "- A\n<!--\n- hidden --> extra", "- A `<!--`\n- middle\n- B `-->`",
            "- <!-- 待補 -->", "- A -->", "- A <!--", "- A ```", "- A\n  ~~~",
            "- A\n 一格", "- A\n\t續行", "  無前項\n- A", "- A\n-   ", "- [標籤] A",
        )
        for criteria in cases:
            with self.subTest(criteria=criteria):
                body = GOOD_ISSUE.replace("- [ ] demo 可用", criteria)
                self.assert_supplement_stopped(body, r"- (?!\[)")

    def test_related_line_whitelist(self):
        cases = (
            "- 上層 #41\n- 參考：#11\n\n或 #42", "<!--\n- 上層 #42\n- 關聯：#9\n-->",
            "前言\n- 上層 #41", "- 上層 #41\n* 其他", "- 上層 #41\n- 其他\n  續行",
            "- 其他 <!--\n- 上層 #41", "- 上層 #41\n- 其他 -->",
            "- 上層 #41\n- 其他 ```", "- 其他 ~~~\n- 上層 #41",
        )
        for related in cases:
            with self.subTest(related=related):
                body = GOOD_ISSUE.replace("- 上層：#1", related)
                self.assert_supplement_stopped(body, r"- 上層")

    def test_related_original_bytes(self):
        related = "## 相關\n\n- 參考：#11  \n\n- 上層#42｜關聯:#9\n- 備註  \n\n"
        body = GOOD_ISSUE.replace("## 相關\n- 上層：#1\n", related)
        result, drive, io = verify(body, "", branch="feat")
        expected = related.replace("上層#", "上層：#")
        self.assert_section_bytes(io, expected)
        self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)

    def test_criteria_rejects_tilde_marker_and_spaced_bracket(self):
        for criteria in ("- A ~~~", "- A\n  ~~~\n  x\n  ~~~", "-  [標籤] A"):
            with self.subTest(criteria=criteria):
                body = GOOD_ISSUE.replace("- [ ] demo 可用", criteria)
                self.assert_supplement_stopped(body, r"- (?!\[)")

    def test_related_keeps_heading_and_line_endings(self):
        for related in ("### 相關\n- 上層 #42\n", "## 相關\r\n- 上層 #42\r\n- 參考：#11\r\n"):
            with self.subTest(related=related):
                body = GOOD_ISSUE.replace("## 相關\n- 上層：#1\n", related)
                result, drive, io = verify(body, "", branch="feat")
                expected = related.replace("上層 #", "上層：#")
                self.assert_section_bytes(io, expected)
                self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)

    def test_checklist_keeps_spacing_after_marker(self):
        body = GOOD_ISSUE.replace("- [ ] demo 可用", "-  匯出")
        result, drive, io = verify(body, "", branch="feat")
        posted = "\n".join(row["body"] for row in io.records if "## 驗收標準" in row["body"])
        self.assertIn("[ ] ", posted)
        self.assertIn("-  匯出", posted.replace("[ ] ", "", 1).splitlines())
        self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)

    def test_parent_followed_by_plain_text_is_not_filled(self):
        for following in ("\n或 #42", "\n其他文字", "\n\n其他文字"):
            with self.subTest(following=following):
                body = GOOD_ISSUE.replace("- 上層：#1", "- 上層 #41" + following)
                result, drive, io = verify(body, "", branch="feat")
                self.assertFalse(io.records)
                self.assertFalse(drive.calls)
                self.assertEqual(result.get("reason"), "coordinator_decision")
        for following in ("\n\n- 參考：#11", "\n\n## 備註\n其他文字"):
            with self.subTest(following=following):
                body = GOOD_ISSUE.replace("- 上層：#1", "- 上層 #41" + following)
                result, drive, io = verify(body, "", branch="feat")
                self.assertTrue(any("- 上層：#41" in row["body"] for row in io.records), result)
                self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)

    def test_unsupported_criteria_stop_before_research(self):
        for criteria in ("* 匯出", "- 匯出\n其他文字", "說明文字\n- 匯出"):
            with self.subTest(criteria=criteria):
                result, drive, io = verify(GOOD_ISSUE.replace("- [ ] demo 可用", criteria), ROOT + EXAMPLE)
                self.assertEqual(names(drive), [])
                self.assertFalse(io.records)
                self.assertEqual(result.get("reason"), "coordinator_decision")

    def test_parent_after_blank_line_rejects_alternative(self):
        for continuation in ("或 #42", "  或 #42"):
            with self.subTest(continuation=continuation):
                body = GOOD_ISSUE.replace("- 上層：#1", "- 上層 #41\n\n" + continuation)
                result, drive, io = verify(body, "", branch="feat")
                self.assertFalse(io.records)
                self.assertFalse(drive.calls)
                self.assertEqual(result.get("reason"), "coordinator_decision")
                self.assertIn("- 上層", result.get("blocker", ""))

    def test_unsupported_criteria_stop_with_format_hint(self):
        for criteria in ("純文字", "- 匯出\n其他文字", "- 匯出\n~~~text\n輸出",
                         "* 匯出", "+ 匯出", "1. 匯出", "- 匯出\n2. 匯入"):
            with self.subTest(criteria=criteria):
                body = GOOD_ISSUE.replace("- [ ] demo 可用", criteria)
                prefix, related = body.split("## 相關")
                body = "## 相關" + related + "\n" + prefix
                result, drive, io = verify(body, "", branch="feat")
                self.assertFalse(io.records)
                self.assertFalse(drive.calls)
                self.assertEqual(result.get("reason"), "coordinator_decision")
                self.assertRegex(result.get("blocker", ""), r"- (?!\[)")

    def test_checklist_only_inserts_boxes_in_original_bytes(self):
        for detail in ("\n  續行  ", "\n\n  - 子項目\n   `文字`"):
            with self.subTest(detail=detail):
                criteria = "## 驗收標準\n- 匯出" + detail + "\n- 匯入  \n\n"
                body = GOOD_ISSUE.replace("## 驗收標準\n- [ ] demo 可用\n\n", criteria)
                result, drive, io = verify(body, "", branch="feat")
                expected = criteria.replace("- 匯出", "- [ ] 匯出").replace("- 匯入", "- [ ] 匯入")
                self.assert_section_bytes(io, expected)
                self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)

    def test_nonstandard_parent_stops_with_accepted_forms(self):
        cases = (
            "- 上層 #41\n  或 #42", "- 上層 #41\n  說明",
            "- 上層 #41\n- 上層 #41", "- 上層 #41\n- 上層待定",
            "- 上層 #41 或 #42", "- 上層 #41 & #42",
            "- 上層 #42（關聯：#9）", "- 上層 #42，關聯：#9",
            "- 上層 #41｜或改為：#42", "- 上層 #41｜關聯：#9 或 #42",
            "上層 #41", "- 原上層 #41", "- 上層 #41 待確認", "- 關聯：#9",
        )
        for listed in cases:
            with self.subTest(listed=listed):
                body = GOOD_ISSUE.replace("- 上層：#1", listed)
                if listed == "- 關聯：#9":
                    body = body.replace("做 demo", "做 demo（上層：#42）")
                result, drive, io = verify(body, "", branch="feat")
                self.assertFalse(io.records)
                self.assertFalse(drive.calls)
                self.assertEqual(result.get("reason"), "coordinator_decision")
                message = result.get("blocker", "")
                self.assertRegex(message, r"- 上層\s*#\w+\b(?!｜)")
                self.assertRegex(message, r"- 上層\s*#\w+｜關聯[：:]?\s*#\w+、#\w+")

    def test_fixed_parent_forms_only_use_related_section(self):
        for parent in ("上層 #42", "上層#42"):
            for suffix in ("", "｜關聯：#9、#10", "｜關聯:#9、#10", "｜關聯 #9", "｜關聯#9、#10"):
                with self.subTest(parent=parent, suffix=suffix):
                    body = GOOD_ISSUE.replace("上層：#1", parent + suffix)
                    result, drive, io = verify(body, "", branch="feat")
                    self.assertTrue(any("## 相關" in row["body"] and "上層：#42" + suffix in row["body"]
                                        for row in io.records), result)
                    self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)
        body = GOOD_ISSUE.replace("做 demo", "做 demo（上層：#41）").replace("上層：#1", "上層 #42")
        result, drive, io = verify(body, "", branch="feat")
        self.assertTrue(any("上層：#42" in row["body"] for row in io.records), result)
        self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)

    def test_nonstandard_parent_stops_before_research(self):
        for listed in ("- 上層 #41\n  或 #42", "- 上層 #41\n\t或 #42", "- 上層 #41｜或改為：#42"):
            with self.subTest(listed=listed):
                result, drive, io = verify(GOOD_ISSUE.replace("- 上層：#1", listed), ROOT + EXAMPLE)
                self.assertEqual(names(drive), [])
                self.assertFalse(io.records)
                self.assertEqual(result.get("reason"), "coordinator_decision")

    def test_fixed_parent_keeps_sibling_items(self):
        for before, after in (("", "\n- 參考：#11"), ("- 參考：#11\n", ""), ("- 參考：#11\n", "\n- 備註：#12")):
            with self.subTest(before=before, after=after):
                listed = before + "- 上層 #42｜關聯 #9" + after
                result, drive, io = verify(GOOD_ISSUE.replace("- 上層：#1", listed), "", branch="feat")
                expected = before + "- 上層：#42｜關聯 #9" + after
                self.assertTrue(any(expected in row["body"] for row in io.records), result)
                self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)

    def test_research_task_forbids_nested_headings(self):
        _, drive, _ = verify(GOOD_ISSUE + ROOT, EXAMPLE)
        task = next(items[0] for name, items in drive.tasks.items() if "research" in name)
        instructions = task.split("【issue 內文】")[0]
        self.assertRegex(instructions, r"(?m)^(?=.*(?:不得|禁止|不可|不要|不能|勿|避免))"
                                       r"(?=.*(?<!#)##(?!#))(?=.*###)(?=.*標題).+$")

    def test_unfillable_sections_require_coordinator(self):
        cases = ((GOOD_ISSUE.replace("## 內容\n新增 demo", "") + ROOT + EXAMPLE, "", 0),
                 (GOOD_ISSUE + ROOT, "## 最小範例\n只有描述", 1))
        for body, summary, count in cases:
            with self.subTest(research=count):
                result, drive, io = verify(body, summary)
                self.assertEqual(len(drive.calls), count)
                if count:
                    self.assertIn("research", names(drive)[0])
                self.assertFalse(io.records)
                self.assertEqual(result.get("reason"), "coordinator_decision")

    def assert_supplement_stopped(self, body, hint):
        result, drive, io = verify(body, ROOT + EXAMPLE)
        self.assertEqual(names(drive), [])
        self.assertFalse(io.records)
        self.assertEqual(result.get("reason"), "coordinator_decision")
        self.assertRegex(result.get("blocker", ""), hint)

    def test_checklist_rejects_comments_and_blocks(self):
        for detail in (" <!-- 一般文字 -->", "\n```html\n<!-- 預期輸出 -->\n```",
                       "\n<!--\n- 註解內的範例\n-->", "\n  保留欄名\n  ```text\n  - 原始資料\n  ```",
                       "\n```text\n- 原始資料\n```"):
            with self.subTest(detail=detail):
                body = GOOD_ISSUE.replace("- [ ] demo 可用", "- 匯出" + detail + "\n- 匯入")
                self.assert_supplement_stopped(body, r"- (?!\[)")

    def test_parent_without_colon_requires_valid_posted_parent(self):
        body = GOOD_ISSUE.replace("上層：#1", "上層 #42")
        result, drive, io = verify(body, "", branch="feat")
        self.assertTrue(any("## 相關" in r["body"] and "上層：#42" in r["body"] for r in io.records), result)
        self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)
        with patch.object(Issue, "issue_comment_records", return_value=[]):
            stopped, drive, io = verify(body, "", branch="feat")
        self.assertTrue(io.records)
        self.assertFalse(drive.calls)
        self.assertTrue(stopped.get("blocker") or stopped.get("decision"), stopped)

    def test_mixed_parent_candidates_are_ambiguous(self):
        body = GOOD_ISSUE.replace("上層：#1", "上層 #41\n- 上層 #42")
        result, drive, io = verify(body, "", branch="feat")
        self.assertFalse(io.records)
        self.assertFalse(drive.calls)
        self.assertTrue(result.get("blocker") or result.get("decision"), result)

    def test_parent_list_under_one_label_is_ambiguous(self):
        for listed in ("上層：#41、#42", "上層 #41、#42", "上層：#41 或是 #42", "上層 #41 & #42"):
            with self.subTest(listed=listed):
                body = GOOD_ISSUE.replace("做 demo", f"做 demo（{listed}）").replace("上層：#1", "關聯：#9")
                result, drive, io = verify(body, "", branch="feat")
                self.assertFalse(io.records)
                self.assertFalse(drive.calls)
                self.assertEqual(result.get("reason"), "coordinator_decision")

    def test_parent_count_covers_whole_parent_field(self):
        for listed in ("上層 #41；#42", "上層 #41 或者 #42", "上層 #41（已關閉），改為 #42"):
            with self.subTest(listed=listed):
                result, drive, io = verify(GOOD_ISSUE.replace("上層：#1", listed), "", branch="feat")
                self.assertFalse(io.records)
                self.assertFalse(drive.calls)
                self.assertEqual(result.get("reason"), "coordinator_decision")
        with self.subTest(listed="上層 #42｜關聯：#9"):
            result, drive, io = verify(GOOD_ISSUE.replace("上層：#1", "上層 #42｜關聯：#9"), "", branch="feat")
            self.assertTrue(any("上層：#42｜關聯：#9" in r["body"] for r in io.records), result)
            self.assertTrue(names(drive) and "test-writer" in names(drive)[0], result)

    def test_lead_repairs_checklist_and_rechecks_posted_text(self):
        body = GOOD_ISSUE.replace("- [ ] demo 可用", "- 匯出後保留欄名") + ROOT + EXAMPLE
        result, drive, io = verify(body, "")
        posted = "\n".join(row["body"] for row in io.records)
        self.assertRegex(posted, r"## 驗收標準\s+[-*]\s+\[ \]\s+匯出後保留欄名", result)
        self.assertNotIn("decision", result)
        self.assertIn("test-writer", names(drive)[0])

        with patch.object(Issue, "issue_comment_records", return_value=[]):
            stopped, drive, io = verify(body, "")
        self.assertTrue(io.records)
        self.assertFalse(drive.calls)
        self.assertTrue(stopped.get("blocker") or stopped.get("decision"), stopped)

    def test_lead_supplies_known_parent(self):
        body = GOOD_ISSUE.replace("上層：#1", "上層#42｜關聯:#9")
        result, drive, io = verify(body, "", branch="feat")
        self.assertNotIn("decision", result)
        self.assertTrue(any("## 相關" in row["body"] and "上層：#42" in row["body"] for row in io.records))
        self.assertIn("test-writer", names(drive)[0])


    def test_invalid_supplement_stops_before_writer(self):
        _, drive, _ = verify(GOOD_ISSUE + ROOT, "## 最小範例\n只描述現象，沒有執行證據。")
        self.assertTrue(drive.calls, "未派研究員")
        self.assertTrue(all("research" in name for name in names(drive)), names(drive))


    def test_unreproduced_escalates_after_research(self):
        result, drive, _ = verify(GOOD_ISSUE + ROOT, "無法重現空值錯誤", "blocked_real")
        self.assertEqual(len(drive.calls), 1)
        self.assertIn("research", names(drive)[0])
        self.assertIn("無法重現空值錯誤", result.get("blocker") or result.get("decision", {}).get("question", ""))


    def test_research_task_requires_evidence(self):
        _, drive, _ = verify(GOOD_ISSUE.replace(SEAM, ""), ROOT + EXAMPLE + SEAM)
        tasks = [tasks[0] for name, tasks in drive.tasks.items() if "research" in name]
        self.assertTrue(tasks, "缺少研究任務")
        for term in ("Root cause", "最小範例", "檔案:行號", "指令", "輸出", "介面：", "抓得到：", "抓不到："):
            self.assertIn(term, tasks[0])
        self.assertRegex(tasks[0], r"實際執行|實跑|實際跑")


    def test_invalid_seams_researched_before_writing(self):
        for invalid in (SEAM.replace("｜抓不到：B", ""), SEAM.replace("介面X.py", "tests/test_demo.py"),
                        "## Test seams\n"):
            with self.subTest(invalid=invalid):
                body = GOOD_ISSUE.replace(SEAM, invalid) + ROOT + EXAMPLE
                result, drive, io = verify(body, SEAM)
                self.assertNotIn("decision", result)
                self.assertIn("research", names(drive)[0])
                self.assertTrue(any(SEAM.strip() in record["body"] for record in io.records))
                self.assertIn("test-writer", names(drive)[1])

    def test_research_before_writing(self):
        for missing in (ROOT, EXAMPLE, SEAM):
            with self.subTest(section=missing.splitlines()[0]):
                body = (GOOD_ISSUE + ROOT + EXAMPLE).replace(missing, "")
                result, drive, io = verify(body, missing)
                self.assertNotIn("decision", result)
                self.assertRegex(names(drive)[0], "research")
                self.assertIn("test-writer", names(drive)[1])
                self.assertTrue(any(missing.strip() in record["body"] for record in io.records))
