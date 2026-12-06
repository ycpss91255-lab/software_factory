"""對 agent／owner 的文字不得要求編輯已發布內容（#312）：PR 描述、issue 內文建立後不編輯（#224），
補充用追加留言，寫錯就關閉另開。掃描程式字串、文件、政策與 i18n，以及 lead 實際產生的任務與上報文字；
同義詞（改寫、補到內文、在 issue 補上「## …」）一併抓。只看沒有否定詞的子句，所以「不編輯 PR 描述」不算。"""
import ast
import glob
import os
import re
import tempfile
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402
import report  # noqa: E402
from test_lead_run import FakeIO, make  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

VERB = (r"更新|修改|編輯|改寫|重寫|補到|補上|補齊|補進|補回|加到|加進|寫進|寫回|改成|修正|"
        r"\b(?:edit|update|modify|rewrite|amend|fill in)\b")
TARGET = (r"(?:PR|pr)\s*(?:描述|內文|本文|description|body)|issue\s*(?:的\s*)?(?:內文|本文|description|body)|"
          r"描述|內文|「##[^」]*」|\b(?:description|body)\b")   # 單獨的「本文」多指 commit 訊息本文，不算
# 「在 issue 補上 …」「請 owner 對照範本補齊」：沒寫出目標，但都是要 owner 改 issue 內文的同義寫法
WHERE = r"在\s*issue\s*(?:內)?\s*(?:" + VERB + r")|請\s*owner.*?(?:" + VERB + ")"
NEG = r"不|勿|別|禁止|無須|\bnot\b|\bnever\b|n't\b|\bno\b|\bwithout\b"
# 禁止語氣延續到同一句後面的子句（「明文禁止：gh issue edit 改內文或標題」）；「不同意」之類的一般否定不延續
CARRY = r"禁止|不得|不要|不用|勿|\bnever\b|\bdo not\b|n't\b"
SENTENCE = re.compile(r"[。；;\n]|\.\s")
CLAUSE = re.compile(r"[，、,:：（）()|｜]")


def edit_requests(text):
    """回傳要求編輯已發布內容的子句：沒有否定詞（也不在同句禁止語氣之後），且同時有編輯動詞與目標，或寫成「在 issue 補上」。"""
    out = []
    for sentence in SENTENCE.split(text):
        carry = False
        for clause in CLAUSE.split(sentence):
            c = clause.strip()
            if re.search(CARRY, c, re.I):
                carry = True
            if not c or carry or re.search(NEG, c, re.I):
                continue
            if (re.search(VERB, c, re.I) and re.search(TARGET, c, re.I)) or re.search(WHERE, c, re.I):
                out.append(c)
    return out


def _py_strings(path):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            yield node.lineno, "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)


def static_texts():
    """(位置, 文字)：程式字串（use、gates、shared、hooks、init）、技能文件與範本、README、政策、設定範例、i18n。"""
    for d in ("use", "gates", "shared", "hooks", "init"):
        for p in sorted(glob.glob(os.path.join(ROOT, d, "**", "*.py"), recursive=True)):
            for line, s in _py_strings(p):
                yield f"{os.path.relpath(p, ROOT)}:{line}", s
    pats = ("../.agents/skills/**/*.md", "../.agents/skills/**/*.txt", "../.agents/skills/**/*.sh",   # skill 在 .agents/skills（#388）
            "README.md", "*.toml", "init/i18n/*.toml")
    for pat in pats:
        for p in sorted(glob.glob(os.path.join(ROOT, pat), recursive=True)):
            with open(p, encoding="utf-8") as f:
                lead_in = ""
                for i, line in enumerate(f, 1):
                    if line.lstrip().startswith("|"):   # 表格列沿用表格前的引言：「禁止（附理由）：」底下的列是禁止清單
                        yield f"{os.path.relpath(p, ROOT)}:{i}", ("禁止：" if "禁止" in lead_in else "") + line
                        continue
                    if line.strip():
                        lead_in = line
                    yield f"{os.path.relpath(p, ROOT)}:{i}", line


class ScannerTest(unittest.TestCase):
    """掃描器本身：要求編輯與同義詞要抓到，禁止編輯與以留言補充不能誤判。"""

    def test_catches_requests_and_synonyms(self):
        for s in ("不同意就在 PR 回覆理由，更新 PR 描述數字並 push",
                  "請 owner 修改 issue 內文", "編輯 PR 描述加上對照", "把 Test seams 改寫進 PR 描述",
                  "把缺的段落補到內文", "請 owner 補上「## Test seams」欄位", "owner 在 issue 補上 Test seams",
                  "請 owner 對照範本補齊內文", "請 owner 對照 templates/issue.md 補齊", "Please update the PR description", "edit the issue body"):
            self.assertTrue(edit_requests(s), s)

    def test_prohibitions_and_comments_are_not_requests(self):
        for s in ("不編輯 PR 描述", "描述建立後不得編輯（不用 gh pr edit）", "新增的 commit 對照以留言補充",
                  "請 owner 追加留言補充「## Test seams」", "不複述 issue 本文", "do not edit the PR description",
                  "PR 描述只放對照表"):
            self.assertEqual(edit_requests(s), [], s)


class NoEditInstructionTest(unittest.TestCase):
    def test_static_texts_never_ask_to_edit_published_content(self):
        bad = [f"{where}: {c}" for where, s in static_texts() for c in edit_requests(s)]
        self.assertEqual(bad, [], "\n".join(bad))

    def test_builder_feedback_task_is_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, _, _ = make(tmp)
            task = r.build_task(feedback="- 測試名稱不清楚")
        self.assertEqual(edit_requests(task), [])
        self.assertIn("留言", task)

    def test_review_tasks_do_not_ask_to_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, _, _ = make(tmp)
            for axis in ("spec", "standards", "tester"):
                self.assertEqual(edit_requests(r.review_task(axis, 12)), [], axis)

    def test_issue_gate_questions_offer_comment_or_reopen(self):
        cases = {"seam_change": "## 任務目標\nx\n",
                 "scope_change": "## Test seams\n- 介面X｜抓得到：A｜抓不到：B\n"}
        for kind, body in cases.items():
            with tempfile.TemporaryDirectory() as tmp:
                r, _, _ = make(tmp, io=FakeIO(body=body))
                q = r.verify(7)["decision"]
            self.assertEqual(q["kind"], kind)
            self.assertEqual(edit_requests(q["question"]), [], q["question"])
            self.assertIn("留言", q["question"])
            self.assertIn("另開", q["question"])

    def test_seam_escalation_options_do_not_ask_to_edit(self):
        for o in report._SEAM_OPTIONS:
            self.assertEqual(edit_requests(o["name"] + "。" + o["impact"]), [], o)


if __name__ == "__main__":
    unittest.main()
