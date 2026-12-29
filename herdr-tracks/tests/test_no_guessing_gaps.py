import tempfile
import unittest

import _paths  # noqa: F401
import coordinator
from test_body_lint import body_lint
from test_coordinator_decide import FakeIO
from test_handoff import blk, handoff
from test_lead_run import GOOD_BUILD, make, ok
from test_red_by_tester_chain import CHAIN, WROTE, chain_drive, val


class CheckCommentCase(unittest.TestCase):
    def check(self, body):
        self.assertTrue(callable(getattr(body_lint, "check_evidence", None)), "缺少留言判定")
        return body_lint.check_evidence(body)


class HandoffItemTest(CheckCommentCase):
    def test_handoff_fields_require_json_backtick_fence(self):
        self.assertEqual(self.check('~~~json\n{"note":"完成"}\n~~~'), [])
        for field in ("decisions", "blockers"):
            for item in ("退回 demo.py:7", "退回"):
                payload = f'{{"{field}":["{item}"]}}'
                standard = self.check(f"```json\n{payload}\n```")
                self.assertEqual(bool(standard), item == "退回", payload)
                for fence, lang in (("~~~", "json"), ("```", ""), ("```", "text"), ("````", "json")):
                    with self.subTest(field=field, item=item, fence=fence, lang=lang):
                        errors = self.check(f"{fence}{lang}\n{payload}\n{fence}")
                        self.assertRegex("\n".join(errors), r"交接格式|```json|三個反引號")

    def test_nonstandard_fence_rejected_beside_valid_final_handoff(self):
        def comment(field, opening, closing):
            block = f'{opening}\n{{\n  "{field}": [\n    "退回 demo.py:7"\n  ]\n}}\n{closing}'
            return handoff.render(block, blk(decisions=["通過 demo.py:9"]))

        for field in ("decisions", "blockers"):
            self.assertEqual(self.check(comment(field, "```json", "```")), [])
            for opening, closing in (("~~~json", "~~~"), ("```", "```")):
                with self.subTest(field=field, opening=opening):
                    errors = self.check(comment(field, opening, closing))
                    self.assertRegex("\n".join(errors), r"交接格式|```json|三個反引號")

    def test_check_each_handoff_even_if_partial_or_followed_by_text(self):
        def comment(field, item, complete):
            data = {field: ["已查 demo.py:7", item]}
            if complete:
                return handoff.render("交接", blk(**data)) + "補充說明"
            return handoff.render("交接", data)

        for complete in (True, False):
            for field, item in (("decisions", "退回"), ("decisions", "未驗證 demo.py:7"),
                                ("blockers", "缺少測試")):
                with self.subTest(complete=complete, field=field, item=item):
                    self.assertEqual(self.check(comment(field, "退回 demo.py:8", complete)), [])
                    self.assertTrue(self.check(comment(field, item, complete)))

    def test_earlier_handoff_checked_when_last_one_is_valid(self):
        def comment(data):
            last = blk(decisions=["通過 demo.py:9"])
            return handoff.render(handoff.render("交接", data), last)

        for complete in (True, False):
            for field, item in (("decisions", "退回"), ("decisions", "未驗證 demo.py:7"),
                                ("blockers", "缺少測試")):
                with self.subTest(complete=complete, field=field, item=item):
                    good, bad = ({field: [text]} for text in ("退回 demo.py:8", item))
                    if complete:
                        good, bad = blk(**good), blk(**bad)
                    self.assertEqual(self.check(comment(good)), [])
                    self.assertTrue(self.check(comment(bad)))

    def test_unmarked_speculation_in_handoff_items_rejected(self):
        def comment(field, item):
            return handoff.render("查核完成 demo.py:7", blk(**{field: [item]}))

        def decision(summary):
            return {"id": "d1", "kind": "approve", "by": "supervisor", "summary": summary}

        self.assertEqual(self.check(comment("blockers", "缺少測試 demo.py:7")), [])
        self.assertEqual(self.check(comment("blockers", "未驗證：可能缺少測試 demo.py:7")), [])
        self.assertEqual(self.check(comment("decisions", decision("退回 demo.py:7"))), [])
        for word in ("應該是", "可能", "推定", "推測", "大概", "或許", "看起來"):
            item = f"{word}缺少測試 demo.py:7"
            for field in ("decisions", "blockers"):
                self.assertTrue(self.check(comment(field, item)), (field, word))
            self.assertTrue(self.check(comment("decisions", decision(item))), word)


def decision_comment(text="退回", basis="rules.md:12"):
    lines = ["coordinator 決定（2026-12-19）", "", f"決定：{text}", "類型：return"]
    if basis is not None:
        lines.append(f"依據：{basis}")
    lines += ["", "[decision:coordinator-0123456789]"]
    return "\n".join(lines) + "\n"


class DecisionLayoutTest(CheckCommentCase):
    def test_posted_decision_layout_requires_basis(self):
        io = FakeIO()
        coordinator.decide(io, "issue", 7, "return", "rules.md:12", "退回", date="2026-12-19")
        self.assertEqual(self.check(io.posted[0][2]), [])
        for basis in (None, "", "見上面"):
            self.assertTrue(self.check(decision_comment(basis=basis)), basis)

    def test_speculative_decision_comment_rejected_even_with_reference(self):
        self.assertEqual(self.check(decision_comment()), [])
        for text in ("可能缺檔", "看起來缺檔", "未驗證：退回", "未驗證：或許缺檔"):
            self.assertTrue(self.check(decision_comment(text=text)), text)
        for basis in ("應該是 rules.md:12", "或許是 rules.md:12", "未驗證 rules.md:12"):
            self.assertTrue(self.check(decision_comment(basis=basis)), basis)


class SectionGapTest(CheckCommentCase):
    def test_section_names_match_by_unicode_letters(self):
        for body in ("- 決定：退回 demo.py:7", "## 決定與理由\n- 退回", "| 決定 | 理由 |", "---"):
            self.assertEqual(self.check(body), [], body)
        for title in ("## 1.1 決定", "### 2.1 阻擋", "## 1）決定", "## （1）決定",
                      "## 1.決定", "## ③ 阻擋", "## <b>決★策</b>"):
            with self.subTest(title=title):
                self.assertEqual(self.check(title + "\n- 退回 demo.py:7"), [])
                self.assertTrue(self.check(title + "\n- 退回"))
        for label in ("#決定", "> 決定", "> ## 決定", "**1.1 決定**"):
            with self.subTest(label=label):
                self.assertIn("## 決定", "\n".join(self.check(label + "\n- 退回 demo.py:7")))

    def test_section_field_continuation_requires_separate_item(self):
        for title in ("決定", "決策", "阻擋"):
            prefix = f"## {title}\n- 退回"
            for basis in ("依據", "根據"):
                self.assertEqual(self.check(prefix + f"\n  {basis}：demo.py:7"), [])
            for field in ("決定", "決策", "阻擋"):
                with self.subTest(title=title, field=field):
                    body = prefix + f" demo.py:7\n  {field}：缺少測試"
                    self.assertRegex("\n".join(self.check(body)), r"另起|另列|新.*項|另.*項")

    def test_require_hash_heading_for_standalone_labels(self):
        self.assertEqual(self.check("說明\n\n---\n\n## 決定\n- 退回 demo.py:7"), [])
        for body in ("決定\n---\n- 退回", "決策\n===\n- 退回", "**決定**\n- 退回",
                     "阻擋\n- 缺少測試", "<h2>決定</h2>\n\n- 退回", "- 決定\n  - 退回",
                     "1. **決策**：\n   - 退回 demo.py:7"):
            with self.subTest(body=body):
                self.assertIn("## 決定", "\n".join(self.check(body)))

    def test_standalone_label_in_continuation_requires_hash_heading(self):
        for good in ("- 說明\n  決定退回的背景\n  - 補充", "- 說明\n~~~\n$ cat x.md\n決定\n~~~"):
            self.assertEqual(self.check(good), [])
        for body in ("- 說明\n  決定\n  - 退回", "- 說明\n\n  **決策**\n  - 退回",
                     "- 說明\n  <b>阻擋</b>\n  - 缺少測試",
                     "## 決定\n- 退回 demo.py:7\n  阻擋\n  - 缺檔 demo.py:8"):
            with self.subTest(body=body):
                self.assertIn("## 決定", "\n".join(self.check(body)))

    def test_numbered_hash_headings_start_sections(self):
        for title in ("## 1. 決定", "### 2. **決策**：", "# 3. 阻擋"):
            with self.subTest(title=title):
                self.assertEqual(self.check(title + "\n- 退回 demo.py:7"), [])
                self.assertTrue(self.check(title + "\n- 退回"))

    def test_indented_decision_and_blocker_checked_independently(self):
        self.assertEqual(self.check("- 決定：退回\n  依據：rules.md:12"), [])
        for field in ("決定：退回，見上面", "阻擋：缺少測試，見上面", "決定：未驗證，退回 demo.py:7"):
            with self.subTest(field=field):
                parent = "- 說明 rules.md:12\n"
                self.assertTrue(self.check(parent + field))
                self.assertTrue(self.check(parent + "  " + field))

    def test_only_complete_trailing_handoff_exempt_from_section(self):
        section = "## 決定\n- 退回 demo.py:7"
        complete = handoff.render(section, blk())
        self.assertEqual(self.check(complete), [])
        partial = '\n```json\n{"decisions":[],"note":"未驗證"}\n```'
        for body in ("## 決定" + partial + "\n- 退回 demo.py:7",
                     section + partial, complete + "\n- 補測 demo.py:8"):
            with self.subTest(body=body):
                self.assertTrue(self.check(body))

    def test_parent_decision_applies_inside_blockers(self):
        for title in ("決定", "決策"):
            with self.subTest(title=title):
                parent = f"## {title}\n"
                item = "- 未驗證 demo.py:7"
                self.assertEqual(self.check(parent + "## 阻擋\n" + item), [])
                self.assertTrue(self.check(parent + "### 阻擋\n" + item))

    def test_decision_applies_through_nested_blockers(self):
        for title in ("決定", "決策"):
            with self.subTest(title=title):
                parent = f"## {title}\n### 阻擋\n"
                item = "- 未驗證 demo.py:7"
                self.assertEqual(self.check(parent + "#### 阻擋\n- 缺檔 demo.py:7"), [])
                self.assertEqual(self.check(parent + "## 阻擋\n" + item), [])
                self.assertTrue(self.check(parent + "#### 阻擋\n" + item))

    def test_marker_in_command_output_does_not_mark_item(self):
        output = "\n~~~\n$ cat x.md\n未驗證\n~~~"
        self.assertEqual(self.check("## 阻擋\n- 未驗證：可能缺檔 demo.py:7" + output), [])
        self.assertTrue(self.check("## 阻擋\n- 可能缺檔 demo.py:7" + output))

    def test_non_list_content_beside_valid_items_rejected(self):
        self.assertEqual(self.check("## 決定說明\n退回的背景"), [])
        self.assertEqual(self.check("## 決定\n- 退回 demo.py:7\n### 說明\n- 補充 demo.py:8"), [])
        for body in ("## 阻擋\n- 缺測試 demo.py:7\n\n> 另缺文件 demo.py:8",
                     "## 決定\n- 退回 demo.py:7\n### 說明\n補充 demo.py:8",
                     "## 決定\n~~~\n$ echo ok\nok\n~~~",
                     "## 決定\n| 退回 | demo.py:7 |"):
            with self.subTest(body=body):
                self.assertRegex("\n".join(self.check(body)), r"清單|列表|[-*+] ")

    def test_command_output_outside_sections_is_literal(self):
        output = "\n~~~\n$ rg 可能 x.md\n可能缺檔\n~~~"
        for body in ("## 檢查" + output, "阻擋：缺少測試" + output,
                     decision_comment(basis=output)):
            with self.subTest(body=body):
                self.assertEqual(self.check(body), [])
        self.assertTrue(self.check("## 檢查\n~~~\n可能缺檔\n~~~"))
        self.assertTrue(self.check("阻擋：可能缺檔" + output))

    def test_quoted_field_matches_unquoted_result(self):
        for good, bad in (("- 阻擋：缺少測試 demo.py:7", "- 阻擋：缺少測試，見上面"),
                          ("**決定**：退回 demo.py:7", "**決定**：退回，見上面"),
                          ("決定：退回 demo.py:7", "決定：未驗證，退回 demo.py:7")):
            for prefix in ("", "> "):
                with self.subTest(prefix=prefix, bad=bad):
                    self.assertEqual(self.check(prefix + good), [])
                    self.assertTrue(self.check(prefix + bad))

    def test_heading_colon_and_bold_order(self):
        for heading in ("## 決定:", "## **阻擋**：", "## **決策**:"):
            with self.subTest(heading=heading):
                self.assertEqual(self.check(heading + "\n- 退回 demo.py:7"), [])
                self.assertTrue(self.check(heading + "\n- 退回，見上面"))


class DecideSpeculationTest(unittest.TestCase):
    def test_decide_rejects_speculation_despite_locatable_basis(self):
        def decide(basis, text):
            io = FakeIO()
            coordinator.decide(io, "issue", 7, "approve", basis, text, date="2026-12-19")
            return io

        self.assertEqual(len(decide("rules.md:12", "通過").posted), 1)
        samples = [("可能是 #59", "通過"), ("看起來 rules.md:12", "通過"),
                   ("https://github.com/o/r/issues/59 應該是這則", "通過")]
        samples += [("rules.md:12", f"{word}可以通過")
                    for word in ("應該是", "可能", "推定", "推測", "大概", "或許", "看起來")]
        samples += [("rules.md:12", "未驗證：通過")]
        for basis, text in samples:
            io = FakeIO()
            with self.subTest(basis=basis, text=text):
                with self.assertRaises(ValueError):
                    coordinator.decide(io, "issue", 7, "approve", basis, text, date="2026-12-19")
                self.assertEqual(io.posted, [])


class FollowupTaskTest(unittest.TestCase):
    def assert_rule(self, task, label):
        self.assertIn("未驗證", task, label)
        self.assertTrue("推測" in task or "猜" in task, label)

    def test_redo_handoff_and_red_conflict_tasks_require_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, _, _ = make(tmp)
            runner.ctx.update(pr=12, round=2, head="a" * 40)
            for axis in ("spec", "standards", "tester", "final"):
                self.assert_rule(runner.redo_handoff_task(axis, 2, ["缺欄位"]), axis)
        with tempfile.TemporaryDirectory() as tmp:
            conflict = dict(GOOD_BUILD, status="red_conflict", blockers=["tests/test_shared.py"])
            drive = chain_drive(builder=[ok(conflict), ok(GOOD_BUILD)])
            drive.on("test-writer", ok(dict(WROTE, red_commits=[], summary="已解開測試衝突")))
            runner, drive, _ = make(tmp, drive=drive, resolved=CHAIN)
            runner.fix(7, "合併 base")
            writer = val(drive.calls[1], "--name")
            self.assertIn("test-writer", writer)
            self.assert_rule(drive.tasks[writer][-1], "red_conflict")


if __name__ == "__main__":
    unittest.main()
