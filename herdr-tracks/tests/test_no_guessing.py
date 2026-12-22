import tempfile
import unittest

import _paths  # noqa: F401
import coordinator
from test_coordinator_decide import FakeIO


from test_body_lint import body_lint
from test_handoff import blk, handoff
from test_lead_run import make


class CommentTest(unittest.TestCase):
    def check(self, body):
        self.assertTrue(callable(getattr(body_lint, "check_evidence", None)), "缺少留言判定")
        return body_lint.check_evidence(body)

    def test_require_evidence_per_item(self):
        def decision(basis):
            return f"coordinator 決定（2026-12-19）\n決定：通過\n依據：{basis}\n類型：approve"

        self.assertTrue(self.check(decision("見上面")))
        for basis in ("rules.md:12", "https://github.com/o/r/issues/59", "\n```\n$ echo ok\nok\n```"):
            self.assertEqual(self.check(decision(basis)), [])
        for field in ("decisions", "blockers"):
            data = blk(**{field: ["缺少檔案 rules.md:12", "退回，見上面"]})
            self.assertTrue(self.check(handoff.render("已查閱 rules.md:12", data)))
        self.assertTrue(self.check("## 審查\n- 阻擋：缺少測試，見上面"))
        self.assertEqual(self.check("## 審查\n- 阻擋：缺少測試 demo.py:7"), [])


    def test_mark_speculation_per_item(self):
        for word in ("應該是", "可能", "推定", "推測", "大概", "或許", "看起來"):
            note = f"{word}缺少設定 demo.py:7"
            marked = "未驗證：" + note
            self.assertTrue(self.check(f"## 審查\n- {marked}\n- {note}"), word)
            self.assertEqual(self.check(f"## 審查\n- {marked}"), [])
            self.assertTrue(self.check(handoff.render(note, blk())), word)
            self.assertEqual(self.check(handoff.render(marked, blk())), [])


    def test_unverified_decision_rejected_even_with_reference(self):
        def comment(item):
            return handoff.render("查核完成 demo.py:7", blk(decisions=[item]))

        self.assertEqual(self.check(comment("退回 demo.py:7")), [])
        for item in ("未驗證：退回 demo.py:7", "未驗證：可能缺檔 demo.py:7"):
            self.assertTrue(self.check(comment(item)), item)


    def test_indented_handoff(self):
        for field in ("decisions", "blockers"):
            with self.subTest(field=field):
                def render(item):
                    body = handoff.render("查核完成", blk(**{field: [item]}))
                    return "\n".join("  " + line for line in body.splitlines())

                self.assertEqual(self.check(render("退回 demo.py:7")), [])
                self.assertTrue(self.check(render("退回，見上面")))


    def test_list_marker_spacing(self):
        for prefix in ("-  決定", "1.   阻擋"):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.check(f"{prefix}：退回 demo.py:7"), [])
                self.assertTrue(self.check(f"{prefix}：退回，見上面"))


    def test_review_section_items(self):
        for title in ("決定", "阻擋"):
            with self.subTest(title=title):
                first = f"## {title}\n- 補測試 demo.py:7\n"
                self.assertEqual(self.check(first + "- 補文件 rules.md:12"), [])
                self.assertTrue(self.check(first + "- 補文件，見上面"))


    def test_placeholder_output(self):
        def review(block):
            return f"阻擋：缺少檔案\n```\n{block}\n```"

        self.assertEqual(self.check(review("$ git status --short\n D demo.py")), [])
        self.assertTrue(self.check(review("見上面\n見上面")))


    def test_unverified_item_under_decision_heading(self):
        self.assertEqual(self.check("## 決定\n- 退回 demo.py:7"), [])
        self.assertEqual(self.check("## 阻擋\n- 未驗證：退回 demo.py:7"), [])
        self.assertTrue(self.check("## 決定\n- 未驗證：退回 demo.py:7"))


    def test_placeholder_file_line(self):
        self.assertEqual(self.check("阻擋：缺少測試 demo.py:1"), [])
        with self.subTest(seam="body_lint"):
            self.assertTrue(self.check("阻擋：缺少測試 見上面.如下:1"))
        with self.subTest(seam="decide"):
            io = FakeIO()
            with self.assertRaises(ValueError):
                coordinator.decide(io, "issue", 7, "approve", "見上面.如下:1", "通過")
            self.assertEqual(io.posted, [])


    def test_section_scope(self):
        for heading in ("# 決定", "## 決定：", "### **決策：**", "#### 阻擋",
                        "##### 決策", "###### 決定", "## 決定\n### 第一項"):
            with self.subTest(heading=heading):
                self.assertEqual(self.check(heading + "\n- 退回 demo.py:7"), [])
                self.assertTrue(self.check(heading + "\n- 退回，見上面"))
        for end in ("## 說明", "# 說明"):
            self.assertEqual(self.check(f"## 阻擋\n- 缺測試 demo.py:7\n{end}\n- 補充"), [])


    def test_section_list(self):
        for body in ("## 決定\n退回，見上面", "## 阻擋\n缺少測試，見上面",
                     "## 決定\n未驗證：退回 demo.py:7", "## 決策\n退回 demo.py:7",
                     "## 阻擋\n> 缺少測試 demo.py:7"):
            with self.subTest(body=body):
                errors = self.check(body)
                self.assertTrue(errors)
                self.assertRegex("\n".join(errors), r"清單|列表|[-*+] ")


    def test_item_continuation(self):
        for body in ("## 決定\n- 退回\n  demo.py:7", "- 阻擋：缺少測試\n  demo.py:7",
                     "## 阻擋\n- 缺少測試\n\n~~~\n$ echo missing\nmissing\n~~~",
                     "## 阻擋\n- 可能缺少測試 demo.py:7\n\n  未驗證"):
            with self.subTest(body=body):
                self.assertEqual(self.check(body), [])
        self.assertTrue(self.check("## 決定\n- 退回 demo.py:7\n  未驗證：原因待查"))
        self.assertTrue(self.check("## 阻擋\n- 未驗證 demo.py:7\n- 缺檔\n  可能遺漏 x.py:3"))


    def test_open_fence(self):
        for body in ("```text\n或許缺測試\n", "~~~\n阻擋：缺少測試", "~~~\nok"):
            with self.subTest(body=body):
                self.assertTrue(self.check(body))
        self.assertEqual(self.check("~~~\nok\n~~~"), [])


    def test_command_literal(self):
        for block in ("$ rg 可能 x.md\n可能缺檔", "$ cat x.md\n未驗證"):
            with self.subTest(block=block):
                self.assertEqual(self.check(f"## 決定\n- 退回\n~~~\n{block}\n~~~"), [])
        for block in ("或許缺測試", "未驗證", "可能缺檔\n$ echo ok\nok"):
            with self.subTest(block=block):
                self.assertTrue(self.check(f"## 決定\n- 退回 demo.py:7\n~~~\n{block}\n~~~"))
        self.assertTrue(self.check("## 決定\n- 可能缺檔\n~~~\n$ cat x.md\n未驗證\n~~~"))


    def test_quoted_field(self):
        for field in ("阻擋", "決定"):
            with self.subTest(field=field):
                self.assertEqual(self.check(f"> {field}：缺少測試 demo.py:7"), [])
                self.assertTrue(self.check(f"> {field}：缺少測試，見上面"))


class TaskTest(unittest.TestCase):
    def test_role_tasks_require_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, _, _ = make(tmp)
            runner.ctx.update(pr=12, round=2, head="a" * 40)
            tasks = {
                "writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
                "builder": runner.build_task(),
                "fix": runner.build_task("修正缺漏"),
                "final": runner.final_task(2, [], {}),
            }
            for axis in ("spec", "standards", "tester"):
                tasks[axis] = runner.review_task(axis, 12)
            for role, task in tasks.items():
                self.assertTrue("未驗證" in task, role)
                self.assertTrue("根據" in task or "依據" in task, role)
                self.assertTrue("推測" in task or "猜" in task, role)


class EvidenceTest(unittest.TestCase):
    def test_decide_requires_locatable_basis(self):
        for basis in ("#59", "rules.md:12", "https://github.com/o/r/issues/59"):
            io = FakeIO()
            coordinator.decide(io, "issue", 7, "approve", basis, "通過")
            self.assertEqual(len(io.posted), 1)
        for basis in ("", "見上面", "依 rules.md", "未驗證 #59"):
            io = FakeIO()
            with self.assertRaises(ValueError, msg=basis):
                coordinator.decide(io, "issue", 7, "approve", basis, "通過")
            self.assertEqual(io.posted, [])
