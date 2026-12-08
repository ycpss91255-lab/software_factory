#!/usr/bin/env python3
import ast
import io
import os
import re
import sys
import tokenize

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import tool_paths  # noqa: E402

SUBS = ("api|pr|issue|repo|release|run|workflow|label|gist|project|ruleset|search|secret|variable|cache|"
        "codespace|org|status|browse|alias|extension|ssh-key|gpg-key")
PY_CALL = re.compile(r'\[\s*"gh"\s*,\s*(?:\*|"(?P<sub>[a-z-]+)")')
MD_CALL = re.compile(rf"(?:^|[\s(;&|])gh\s+(?:{SUBS})\b")
JS_CALL = re.compile(rf"^\s*(?:\$\s+)?(?:GH_TOKEN=\S+\s+)?gh\s+(?:{SUBS})\b")
SKIP_DIRS = {"tests", "__pycache__", ".git", "node_modules"}
KIND = {".py": "py", ".md": "md", ".js": "js"}
OS_EXEC = re.compile(r"system|popen|exec\w*|spawn\w*|posix_spawn\w*|fork\w*")


def _explicit(line):
    return "GH_TOKEN" in line or "--user" in line or "env=" in line


def _is_gh_branch(test):
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Subscript)
            and isinstance(test.left.slice, ast.Constant) and test.left.slice.value == 0
            and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)
            and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value == "gh")


def _mentions_token(node):
    return any(isinstance(n, ast.Constant) and n.value == "GH_TOKEN" for n in ast.walk(node))


def _requires_token(fn):
    for branch in ast.walk(fn):
        if isinstance(branch, ast.If) and _is_gh_branch(branch.test):
            for inner in (n for stmt in branch.body for n in ast.walk(stmt)):
                if (isinstance(inner, ast.If) and _mentions_token(inner.test)
                        and any(isinstance(n, ast.Raise) for stmt in inner.body for n in ast.walk(stmt))):
                    return True
    return False


def _is_exec(node):
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    owner = node.func.value
    if not isinstance(owner, ast.Name):
        return False
    return owner.id == "subprocess" or (owner.id == "os" and OS_EXEC.fullmatch(node.func.attr) is not None)


def _local_callables(tree):
    names, imported = set(), set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(n.name)
            a = n.args
            names.update(x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            imported.update((x.asname or x.name).split(".")[0] for x in n.names)
    return names - imported


def _gh_calls_local(tree):
    local = _local_callables(tree)
    parent = {id(c): p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    for n in ast.walk(tree):
        if (isinstance(n, ast.List) and n.elts and isinstance(n.elts[0], ast.Constant)
                and n.elts[0].value == "gh"):
            p = parent.get(id(n))
            while p is not None and not isinstance(p, ast.Call):
                p = parent.get(id(p))
            if p is None or not isinstance(p.func, ast.Name) or p.func.id not in local:
                return False
    return True


def _guarded_module(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    if any(isinstance(n, ast.ImportFrom) and n.module in ("subprocess", "os") for n in ast.walk(tree)):
        return False
    if any(isinstance(n, ast.Import) and any(x.name in ("subprocess", "os") and x.asname for x in n.names)
           for n in ast.walk(tree)):
        return False
    if not _gh_calls_local(tree):
        return False
    runners = [n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and _requires_token(n)]
    inside = {id(n) for r in runners for n in ast.walk(r) if _is_exec(n)}
    calls = [n for n in ast.walk(tree) if _is_exec(n)]
    return bool(calls) and all(id(n) in inside for n in calls)


def _code_lines(text):
    lines = text.splitlines()
    if len(lines) != len(io.StringIO(text).readlines()):
        return [line.split("#", 1)[0] for line in lines]
    try:
        cuts = {t.start[0]: t.start[1] for t in tokenize.generate_tokens(io.StringIO(text).readline)
                if t.type == tokenize.COMMENT}
    except (tokenize.TokenError, SyntaxError):
        return [line.split("#", 1)[0] for line in lines]
    return [line[:cuts[n]] if n in cuts else line for n, line in enumerate(lines, 1)]


def scan_text(text, kind):
    out, fenced = [], False
    guarded = kind == "py" and _guarded_module(text)
    code = _code_lines(text) if kind == "py" else text.splitlines()
    for n, (line, src) in enumerate(zip(text.splitlines(), code), 1):
        if kind == "md":
            if line.lstrip().startswith("```"):
                fenced = not fenced
                continue
            hit = fenced and MD_CALL.search(line)
        elif kind == "js":
            hit = JS_CALL.search(line)
        else:
            m = PY_CALL.search(src)
            hit = not guarded and m and (m.group("sub") is None or re.fullmatch(SUBS, m.group("sub")))
        if hit and not _explicit(src):
            out.append((line, n))
    return out


def scan_tree(root):
    res = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for f in sorted(files):
            kind = KIND.get(os.path.splitext(f)[1])
            if not kind or f == "ghscan.py":
                continue
            p = os.path.join(d, f)
            with open(p, encoding="utf-8", errors="replace") as fh:
                res += [(p, n, t) for t, n in scan_text(fh.read(), kind)]
    return res


def default_roots():
    ht = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    return [ht, tool_paths.skills_dir(ht)]


def scan_default():
    return [x for r in default_roots() for x in scan_tree(r)]


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else default_roots()[0]
    res = scan_tree(root) if len(sys.argv) > 1 else scan_default()
    for p, n, t in res:
        print(f"{os.path.relpath(p, root)}:{n}: {t.strip()}")
    print(f"{len(res)} 處沒帶明確帳號" if res else "0 處違規")
    sys.exit(1 if res else 0)


if __name__ == "__main__":
    main()
