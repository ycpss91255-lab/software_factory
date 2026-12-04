"""explicit_consent 掃描（#290）：註冊表與原始碼中所有「同意詞型」的題目與項目都必須設 explicit_consent=True，
忘了設就失敗，才不會有人新增高風險同意卻被 Enter 預設放行。同意詞型：名稱、id、鍵、提示或驗證函式提到 consent、agree、PHRASE、同意詞。"""
import ast
import os
import re
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import init  # noqa: E402
import guided  # noqa: E402

INIT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "init")
RX = re.compile(r"consent|agree|PHRASE|同意詞", re.I)


def _calls():
    for fn in sorted(os.listdir(INIT_DIR)):
        if not fn.endswith(".py"):
            continue
        with open(os.path.join(INIT_DIR, fn), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f_ = node.func
                name = f_.attr if isinstance(f_, ast.Attribute) else getattr(f_, "id", "")
                if name in ("Question", "Item"):
                    yield fn, name, node


def _explicit_true(node):
    return any(k.arg == "explicit_consent" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords)


class SourceScanTest(unittest.TestCase):
    def test_the_scan_finds_the_known_consent_declarations(self):
        found = [(fn, n) for fn, n, c in _calls() if RX.search(ast.unparse(c))]
        self.assertIn(("init_sandbox.py", "Question"), found)
        self.assertIn(("init_sandbox.py", "Item"), found)

    def test_every_consent_style_question_and_item_in_the_source_sets_explicit_consent_true(self):
        bad = [f"{fn}:{n.lineno} {name}" for fn, name, n in _calls() if RX.search(ast.unparse(n)) and not _explicit_true(n)]
        self.assertEqual(bad, [], "同意詞型的題目或項目必須設 explicit_consent=True：" + "、".join(bad))

    def test_the_fields_exist_and_default_to_false(self):
        self.assertIs(getattr(init.Item("x", 1, lambda c: None, "q", lambda c: None), "explicit_consent", None), False)
        self.assertIs(getattr(guided.Question("x", "x", "p", "h", lambda v: v), "explicit_consent", None), False)


class RegistryScanTest(unittest.TestCase):
    def test_every_consent_style_item_and_question_in_the_registry_is_explicit(self):
        init.reset_registry()
        self.addCleanup(init.reset_registry)
        for it in init.items():
            if RX.search(it.name) or any(RX.search(q.id + " " + q.key + " " + q.prompt) for q in it.questions):
                self.assertIs(getattr(it, "explicit_consent", None), True, it.name)
                for q in it.questions:
                    self.assertIs(getattr(q, "explicit_consent", None), True, q.id)
                    self.assertIsNone(q.default, q.id)


if __name__ == "__main__":
    unittest.main()
