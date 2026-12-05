"""不以 agent prompt 通知 coordinator（#368）：訊息打進 coordinator 的輸入框，在 coordinator 那端與使用者親自輸入無法區分。

強制方式：原始碼掃描（AST）——任何程式檔對 coordinator 名稱組 `agent prompt`（herdr argv 或 herdr_drive.prompt_agent 的對象）即失敗；
名稱經變數轉手（含多層賦值、字串拼接、環境變數）也追得到。#371 起 lead 也不回傳 coordinator，狀態以 forge 為準（見 test_forge_source）。
繞過測試：以變數組出 coordinator 名稱的 prompt 呼叫，預期被掃描擋下。
抓不到：名稱完全不含 coordinator 字樣、也不經任何含此字樣的來源（例如寫死另一個 agent 名稱）；那類呼叫另由
test_no_prompt_suggestion 的「agent prompt 只在 herdr_drive.prompt_agent」與 prompt_agent 的呼叫端清單限制。
"""
import ast
import glob
import os
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
KEY = "coord"


def _assigned_names(target):
    return [n.id for n in ast.walk(target) if isinstance(n, ast.Name)]


def _mentions(expr, tainted):
    for n in ast.walk(expr):
        if isinstance(n, ast.Name) and (n.id in tainted or KEY in n.id.lower()):
            return True
        if isinstance(n, ast.Attribute) and KEY in n.attr.lower():
            return True
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and KEY in n.value.lower():
            return True
        if isinstance(n, ast.arg) and KEY in n.arg.lower():
            return True
    return False


SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _walk_scope(scope):
    """scope 內的節點，不進入巢狀的函式或類別（它們各自是一個範圍）。"""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, SCOPES):
            todo.extend(ast.iter_child_nodes(n))


def _tainted(scope, inherited=frozenset()):
    """同一範圍內，含 coordinator 字樣的來源經賦值轉手的變數名（不動點）；巢狀範圍繼承外層（閉包）。"""
    tainted, changed = set(inherited), True
    while changed:
        changed = False
        for n in _walk_scope(scope):
            pairs = []
            if isinstance(n, ast.Assign):
                pairs = [(t, n.value) for t in n.targets]
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and n.value is not None:
                pairs = [(n.target, n.value)]
            elif isinstance(n, (ast.For, ast.comprehension)):
                pairs = [(n.target, n.iter)]
            elif isinstance(n, ast.withitem) and n.optional_vars is not None:
                pairs = [(n.optional_vars, n.context_expr)]
            for t, v in pairs:
                if _mentions(v, tainted):
                    for name in _assigned_names(t):
                        if name not in tainted:
                            tainted.add(name)
                            changed = True
    return tainted


def _argv_prompt_targets(seq):
    """一串引數裡 "agent", "prompt" 之後的那一個（對象）。"""
    out = []
    for i in range(len(seq) - 2):
        a, b = seq[i], seq[i + 1]
        if all(isinstance(x, ast.Constant) for x in (a, b)) and (a.value, b.value) == ("agent", "prompt"):
            out.append(seq[i + 2])
    return out


def coordinator_prompts(src, fname="<src>"):
    """回傳 [(檔名, 行號)]：對 coordinator 名稱組 agent prompt 的位置。"""
    hits = []

    def scan(scope, inherited):
        tainted = _tainted(scope, inherited)
        for n in _walk_scope(scope):
            if isinstance(n, SCOPES):
                scan(n, tainted)
                continue
            targets = []
            if isinstance(n, ast.Call):
                f = n.func
                fn = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
                if fn == "prompt_agent":
                    targets += n.args[2:3] + [k.value for k in n.keywords if k.arg == "target"]
                targets += _argv_prompt_targets(n.args)
            elif isinstance(n, (ast.List, ast.Tuple)):
                targets += _argv_prompt_targets(n.elts)
            if any(_mentions(t, tainted) for t in targets):
                hits.append((fname, n.lineno))
    scan(ast.parse(src), frozenset())
    return sorted(set(hits))


def program_files():
    out = [p for _, p in _paths.code_files()]
    for d in ("hooks", "gates"):
        out += glob.glob(os.path.join(ROOT, d, "*.py"))
    return sorted(out)


class NoCoordinatorPromptTest(unittest.TestCase):
    def test_no_program_file_prompts_the_coordinator(self):
        hits = []
        for p in program_files():
            hits += coordinator_prompts(open(p, encoding="utf-8").read(), os.path.basename(p))
        self.assertEqual(hits, [])

    def test_scanner_covers_the_known_prompt_sites(self):
        """掃描本身沒壞：真的有 prompt_agent 呼叫端被看過（lead、coordinator、herdr_drive），只是對象都不是 coordinator。"""
        seen = set()
        for p in program_files():
            tree = ast.parse(open(p, encoding="utf-8").read())
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "prompt_agent":
                    seen.add(os.path.basename(p))
        self.assertEqual(seen, {"lead.py", "coordinator.py", "herdr_drive.py"})


class BypassTest(unittest.TestCase):
    def test_variable_built_coordinator_name_is_caught(self):
        cases = (
            "who = a.coordinator\nhd.prompt_agent(call, read, who, msg)\n",
            "x = os.environ['HERDR_COORDINATOR']\ny = 'main-' + x\nz = y\nprompt_agent(c, r, z, m, kind='claude')\n",
            "name = cfg.get('coordinator_name')\nherdr('agent', 'prompt', name, line)\n",
            "def f(coord_name, line):\n    run(['agent', 'prompt', coord_name, line])\n",
            "t = self.coordinator\nrun(['--machine', 'M', 'agent', 'prompt', t, 'hi'])\n",
            "prompt_agent(c, r, target=f'{self.coordinator}', text='x')\n",
            "for who in coordinators:\n    herdr('agent', 'prompt', who, 'x')\n",
        )
        for src in cases:
            self.assertTrue(coordinator_prompts(src), src)

    def test_lead_targets_are_not_flagged(self):
        for src in ("prompt_agent(c, r, lead_name(n), text, kind=kind)\n",
                    "name = f'i{n}-claude-lead'\nprompt_agent(c, r, name, msg)\n",
                    "herdr('agent', 'prompt', a.name, msg)\n"):
            self.assertEqual(coordinator_prompts(src), [], src)


if __name__ == "__main__":
    unittest.main()
