import ast
import glob
import os
import unittest

import _paths  # noqa: F401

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
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, SCOPES):
            todo.extend(ast.iter_child_nodes(n))


def _tainted(scope, inherited=frozenset()):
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
    out = []
    for i in range(len(seq) - 2):
        a, b = seq[i], seq[i + 1]
        if all(isinstance(x, ast.Constant) for x in (a, b)) and (a.value, b.value) == ("agent", "prompt"):
            out.append(seq[i + 2])
    return out


def coordinator_prompts(src, fname="<src>"):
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
        seen = set()
        for p in program_files():
            tree = ast.parse(open(p, encoding="utf-8").read())
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "prompt_agent":
                    seen.add(os.path.basename(p))
        self.assertEqual(seen, {"lead.py", "coordinator.py", "herdr_drive.py", "approvals.py"})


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
