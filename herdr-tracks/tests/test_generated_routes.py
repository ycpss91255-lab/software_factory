import ast
from pathlib import Path
import unittest


USE = Path(__file__).resolve().parents[1] / "use"


def direct_post(call, location):
    if isinstance(call, (ast.List, ast.Tuple)):
        return posts_comment(call)
    name = getattr(call.func, "attr", getattr(call.func, "id", ""))
    if name in {"comment", "pr_comment"}:
        return location != ("lead_io.py", "send_generated")
    if name == "_comment":
        return location not in {("lead_io.py", "comment"), ("lead_io.py", "pr_comment")}
    args = [a.value if isinstance(a, ast.Constant) else None for a in call.args]
    if location == ("lead_io.py", "_deliver") and args[:2] == [None, "comment"]:
        return False
    return (name in {"gh", "_gh"} and args[1:2] == ["comment"]
            or posts_comment(call))


def posts_comment(node):
    items = node.args if isinstance(node, ast.Call) else node.elts
    words = [a.value if isinstance(a, ast.Constant) else None for a in items]
    for i, word in enumerate(words[:-1]):
        if word in ("issue", "pr"):
            if words[i + 1] == "comment":
                return True
            if words[i + 1] == "close" and any(
                isinstance(w, str) and w.split("=")[0] in ("--comment", "-c") for w in words[i + 2:]
            ):
                return True
    return False


class GeneratedRoutes(unittest.TestCase):
    def test_generated_comments_cannot_bypass_send_generated(self):
        violations = []
        for path in sorted(USE.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            for call in ast.walk(tree):
                if not isinstance(call, (ast.Call, ast.List, ast.Tuple)):
                    continue
                scope = parents[call]
                if isinstance(scope, ast.Tuple) and isinstance(parents.get(scope), ast.Compare):
                    continue
                while not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                    scope = parents[scope]
                location = str(path.relative_to(USE)), getattr(scope, "name", "")
                if direct_post(call, location):
                    violations.append(f"{location[0]}:{call.lineno} {location[1]}")
        self.assertEqual(violations, [])
