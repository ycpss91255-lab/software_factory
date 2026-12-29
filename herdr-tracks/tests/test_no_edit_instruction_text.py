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
          r"描述|內文|「##[^」]*」|\b(?:description|body)\b")
WHERE = r"在\s*issue\s*(?:內)?\s*(?:" + VERB + r")|請\s*owner.*?(?:" + VERB + ")"
NEG = r"不|勿|別|禁止|無須|\bnot\b|\bnever\b|n't\b|\bno\b|\bwithout\b"
CARRY = r"禁止|不得|不要|不用|勿|\bnever\b|\bdo not\b|n't\b"
SENTENCE = re.compile(r"[。；;\n]|\.\s")
CLAUSE = re.compile(r"[，、,:：（）()|｜]")
PATH = re.compile(r"[A-Za-z0-9_.~<>{}-]*(?:/[A-Za-z0-9_.<>{}-]+)+/?")


def edit_requests(text):
    out = []
    for sentence in SENTENCE.split(text):
        carry = False
        for clause in CLAUSE.split(sentence):
            c = clause.strip()
            bare = PATH.sub(" ", c)
            if re.search(CARRY, c, re.I):
                carry = True
            if not c or carry or re.search(NEG, c, re.I):
                continue
            if (re.search(VERB, bare, re.I) and re.search(TARGET, c, re.I)) or re.search(WHERE, bare, re.I):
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
    for d in ("use", "gates", "shared", "hooks", "init"):
        for p in sorted(glob.glob(os.path.join(ROOT, d, "**", "*.py"), recursive=True)):
            for line, s in _py_strings(p):
                yield f"{os.path.relpath(p, ROOT)}:{line}", s
    pats = ("../skills/**/*.md", "../skills/**/*.txt", "../skills/**/*.sh",
            "README.md", "*.toml", "init/i18n/*.toml")
    for pat in pats:
        for p in sorted(glob.glob(os.path.join(ROOT, pat), recursive=True)):
            with open(p, encoding="utf-8") as f:
                lead_in = ""
                for i, line in enumerate(f, 1):
                    if line.lstrip().startswith("|"):
                        yield f"{os.path.relpath(p, ROOT)}:{i}", ("禁止：" if "禁止" in lead_in else "") + line
                        continue
                    if line.strip():
                        lead_in = line
                    yield f"{os.path.relpath(p, ROOT)}:{i}", line


class ScannerTest(unittest.TestCase):
    def test_catches_requests_and_synonyms(self):
        for s in ("不同意就在 PR 回覆理由，更新 PR 描述數字並 push",
                  "請 owner 修改 issue 內文", "編輯 PR 描述加上對照", "把 Test seams 改寫進 PR 描述",
                  "把缺的段落補到內文", "請 owner 補上「## Test seams」欄位", "owner 在 issue 補上 Test seams",
                  "請 owner 對照範本補齊內文", "請 owner 對照 templates/issue.md 補齊", "Please update the PR description", "edit the issue body"):
            self.assertTrue(edit_requests(s), s)

    def test_paths_containing_edit_are_not_requests(self):
        for s in ("執行 python3 -I /ws/.worktree/fix-637-agy-edit-guard/herdr-tracks/gates/body_lint.py pr --body-file <檔案>",
                  "寫好描述後執行 /ws/.worktree/fix-637-agy-edit-guard/herdr-tracks/gates/body_lint.py 檢查 PR 描述",
                  "以 .worktree/feat-1-edit-body/herdr-tracks/gates/commit_lint.py 檢查 body"):
            self.assertEqual(edit_requests(s), [], s)

    def test_requests_next_to_paths_are_still_caught(self):
        for s in ("edit the issue body at /ws/.worktree/a-edit-b/x.md",
                  "依 /ws/.worktree/fix-1-edit/out.txt 更新 PR 描述", "更新PR/issue描述",
                  "Please update the description/body"):
            self.assertTrue(edit_requests(s), s)

    def test_prohibitions_and_comments_are_not_requests(self):
        for s in ("不編輯 PR 描述", "描述建立後不得編輯（不用 gh pr edit）", "新增的 commit 對照以留言補充",
                  "請 owner 追加留言補充「## Test seams」", "不複述 issue 本文", "do not edit the PR description",
                  "PR 描述只放對照表"):
            self.assertEqual(edit_requests(s), [], s)


class NoEditInstructionTest(unittest.TestCase):
    def test_static_texts_cover_the_skill_sources(self):
        where = {w.rsplit(":", 1)[0] for w, _ in static_texts()}
        self.assertIn(os.path.join("..", "skills", "tdd-workflow", "SKILL.md"), where)

    def test_static_texts_never_ask_to_edit_published_content(self):
        bad = [f"{where}: {c}" for where, s in static_texts() for c in edit_requests(s)]
        self.assertEqual(bad, [], "\n".join(bad))

    def test_builder_feedback_task_is_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, _, _ = make(tmp)
            task = r.build_task(feedback="- 測試名稱不清楚")
        self.assertEqual(edit_requests(task), [])
        self.assertIn("留言", task)

    def test_reviewers_accept_complete_pr_comments_after_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, _, _ = make(tmp)
            runner.ctx.update(pr=12, round=2, head="a" * 40)
            tasks = {axis: runner.review_task(axis, 12) for axis in ("spec", "standards", "tester")}
            tasks["final"] = runner.final_task(2, [], {})
        for role, task in tasks.items():
            with self.subTest(role=role):
                self.assertRegex(task, r"PR\s*描述[^。\n]*建立後[^。\n]*(?:不得|不可|禁止)編輯")
                for item in ("對照表", "缺口", "項數"):
                    self.assertRegex(task, rf"{item}[^。\n]*以\s*PR\s*留言為準")
                self.assertRegex(task, r"留言(?:齊全|完整|補齊)[^。\n]*完成")

    def test_reviewers_judge_by_comments_when_a_decision_asks_for_description_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, _, _ = make(tmp)
            runner.ctx.update(pr=12, round=2, head="a" * 40)
            tasks = {axis: runner.review_task(axis, 12) for axis in ("spec", "standards", "tester")}
            tasks["final"] = runner.final_task(2, [], {})
        for role, task in tasks.items():
            with self.subTest(role=role):
                self.assertRegex(task, r"即使[^。\n]*決定[^。\n]*PR\s*描述補齊[^。\n]*以[^。\n]*留言(?:判斷|為準)")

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
