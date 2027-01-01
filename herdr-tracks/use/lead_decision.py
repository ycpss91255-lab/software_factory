import argparse
import ast
from collections import Counter
import functools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lead_inputs  # noqa: E402


class Unverified(ValueError):
    pass


def snapshot(root):
    files = {}
    if root.is_symlink() or not root.is_dir():
        raise ValueError
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


def discovered(tree, aliases, inherited=None):
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    names = {node.name for node in classes}
    if len(names) != len(classes):
        raise ValueError
    local_names = set()
    if inherited is not None:
        for method in ast.walk(tree):
            if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                globals_ = {name for stmt in ast.walk(method) if isinstance(stmt, ast.Global) for name in stmt.names}
                local_names.update(n for n in ast.walk(method) if isinstance(n, ast.Name) and n.id not in globals_)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "load_tests":
            raise ValueError
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, (ast.Store, ast.Del)):
            name = node.id if isinstance(node, ast.Name) else node.attr
            if node in local_names and name.startswith("test") and name not in names:
                continue
            if name in names or name.startswith("test") or name == "load_tests":
                raise ValueError
    for cls in classes:
        methods = [node for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and node.name.startswith("test")]
        if not methods:
            continue
        bases = {ast.unparse(base) for base in cls.bases}
        if not bases.intersection(aliases) and cls.name not in (inherited or {}):
            raise ValueError
        if len({m.name for m in methods}) != len(methods):
            raise ValueError
        for method in methods:
            yield cls.name, method


def preserves_block(before, after):
    editable = (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Import, ast.ImportFrom, ast.Pass)
    remaining = iter(after)
    for statement in before:
        if isinstance(statement, editable):
            continue
        if not any(preserves_node(statement, candidate) for candidate in remaining):
            return False
    return True


def preserves_node(before, after):
    if type(before) is not type(after):
        return False
    if not isinstance(before, ast.AST):
        return before == after
    if not isinstance(before, (ast.stmt, ast.ExceptHandler, ast.match_case)):
        return ast.dump(before) == ast.dump(after)
    for field, original in ast.iter_fields(before):
        current = getattr(after, field)
        if field in ("body", "orelse", "finalbody") and isinstance(original, list):
            if not preserves_block(original, current):
                return False
        elif isinstance(original, list):
            if len(original) != len(current) or not all(
                preserves_node(left, right) for left, right in zip(original, current)
            ):
                return False
        elif isinstance(original, ast.AST):
            if not preserves_node(original, current):
                return False
        elif original != current:
            return False
    return True


def inventory(files, paths, inherited=None):
    tests, bodies, skips = Counter(), {}, Counter()
    for path in paths:
        tree = ast.parse(files[path])
        aliases = {}
        for statement in tree.body:
            if isinstance(statement, ast.ImportFrom):
                for item in statement.names:
                    aliases[item.asname or item.name] = f"{statement.module}.{item.name}"
            elif isinstance(statement, ast.Import):
                for item in statement.names:
                    aliases[item.asname or item.name] = item.name
        bases = {name for name, target in aliases.items()
                 if target in ("unittest.TestCase", "unittest.IsolatedAsyncioTestCase")}
        bases.update(f"{name}.{case}" for name, target in aliases.items() if target == "unittest"
                     for case in ("TestCase", "IsolatedAsyncioTestCase"))
        for owner, method in discovered(tree, bases, inherited):
            key = path, owner, method.name
            tests[key] += 1
            for decorator in method.decorator_list:
                skips[key, ast.dump(decorator)] += 1
            bodies[key] = method.body
    return tests, bodies, skips


def check_import(node, bound):
    if getattr(node, "module", None) == "__future__":
        raise ValueError
    for item in node.names:
        name = item.asname or item.name.split(".")[0]
        if name == "*" or name in bound:
            raise ValueError
        bound.add(name)


def original_import(node, existing, bound):
    for original in existing:
        if type(node) is not type(original) or any(
            getattr(node, field, None) != getattr(original, field, None) for field in ("module", "level")
        ):
            continue
        kept, added = [ast.dump(item) for item in original.names], []
        for item in node.names:
            if kept and ast.dump(item) == kept[0]:
                kept.pop(0)
            else:
                added.append(item)
        if not kept and added:
            node.names = added
            check_import(node, bound)
            return original
    return node


def local_imports(method, scope=()):
    for node in ast.iter_child_nodes(method):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield (scope, ast.dump(node)), node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield from local_imports(node, (*scope, node.name))
        else:
            yield from local_imports(node, scope)


def plain_definition(node, decorators=()):
    if getattr(node, "type_params", ()) or any(
        not isinstance(item, ast.Name) or item.id not in decorators for item in node.decorator_list
    ):
        return False
    for value in (*node.args.defaults, *node.args.kw_defaults):
        if value is not None:
            ast.literal_eval(value)
    annotations = [arg.annotation for arg in ast.walk(node.args) if isinstance(arg, ast.arg)]
    return all(isinstance(value, (ast.Name, ast.Constant)) or value is None
               for value in [*annotations, node.returns])


def bind_literal(node, reserved):
    if not isinstance(node, ast.Assign) or not all(
        isinstance(target, ast.Name) and not target.id.startswith("__") and target.id not in reserved
        for target in node.targets
    ):
        return False
    if any(isinstance(item, ast.Call) for item in ast.walk(node.value)):
        return False
    ast.literal_eval(node.value)
    reserved.update(target.id for target in node.targets)
    return True


def fixed_structure(source, methods, classes, imports, bound, keep_bodies=False, inherited=None, existing=()):
    additions = inherited is not None
    tree = ast.parse(source)
    retained = []
    if additions:
        bound.update(("setUpModule", "tearDownModule", "load_tests"))
    for node in tree.body:
        if additions and bind_literal(node, bound):
            continue
        if (additions and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name not in bound
                and not node.name.startswith("__") and plain_definition(node)):
            bound.add(node.name)
            continue
        if additions and isinstance(node, (ast.Import, ast.ImportFrom)) and not imports[ast.dump(node)]:
            node = original_import(node, [item for item in existing if imports[ast.dump(item)]], bound)
        if isinstance(node, (ast.Import, ast.ImportFrom)) and not imports[ast.dump(node)]:
            check_import(node, bound)
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports[ast.dump(node)] -= 1
        if isinstance(node, ast.ClassDef):
            if node.name not in classes and node.name in bound:
                raise ValueError
            members = []
            reserved_names = bound | set(dir(unittest.IsolatedAsyncioTestCase)) if additions else set()
            if additions:
                reserved_names.update(inherited.get(node.name, ()))
            new_class = additions and node.name not in classes
            if new_class:
                bound.add(node.name)
                reserved_names = set()
            decorators = {"classmethod", "staticmethod"} - bound if new_class else set()
            for member in node.body:
                if new_class and isinstance(member, ast.Pass):
                    continue
                if additions and (new_class or node.name in inherited) and bind_literal(member, reserved_names):
                    decorators.difference_update(reserved_names)
                    continue
                if additions and isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if (node.name not in classes or
                            (node.name in inherited and member.name not in reserved_names
                             and not member.name.startswith("__"))):
                        if not plain_definition(member, decorators):
                            raise ValueError
                        decorators.discard(member.name)
                        reserved_names.add(member.name)
                        if not member.name.startswith("test"):
                            continue
                    elif member.name.startswith("test") and (node.name, member.name) not in methods:
                        raise ValueError
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and member.name.startswith("test"):
                    key = node.name, member.name
                    previous = methods.get(key, Counter()).copy()
                    reserved = bound.copy()
                    for signature, statement in local_imports(member):
                        if previous[signature]:
                            previous[signature] -= 1
                        else:
                            check_import(statement, reserved)
                    if not keep_bodies:
                        member.body = []
                    if key not in methods:
                        continue
                members.append(member)
            node.body = members
            if node.name not in classes and not members and not node.decorator_list:
                if new_class and not node.bases and not node.keywords and not getattr(node, "type_params", ()):
                    continue
                if len(node.bases) != 1 or node.keywords:
                    raise ValueError
                if additions and (getattr(node, "type_params", ()) or any(
                    not isinstance(item, (ast.Name, ast.Attribute, ast.Load)) for item in ast.walk(node.bases[0])
                )):
                    raise ValueError
                continue
        retained.append(node)
    tree.body = retained
    return ast.dump(tree)


def allowed_edits(before, after, paths, tests, inherited=None):
    keep_bodies = inherited is not None
    for path in paths:
        source = before.get(path, b"")
        tree = ast.parse(source)
        methods = {
            (cls.name, method.name): Counter(signature for signature, _ in local_imports(method))
            for cls in tree.body if isinstance(cls, ast.ClassDef)
            for method in cls.body if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
            and (path, cls.name, method.name) in tests
        }
        existing = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))]
        imports = Counter(map(ast.dump, existing))
        classes = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
        bound = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        bound.update(node.arg for node in ast.walk(tree) if isinstance(node, ast.arg))
        bound.update(node.name for node in ast.walk(tree)
                     if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)))
        bound.update(node.asname or node.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.alias))
        prior = fixed_structure(source, methods, classes, imports.copy(), set(), keep_bodies)
        if keep_bodies:
            bound.update(node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute))
        if prior != fixed_structure(after[path], methods, classes, imports, bound, keep_bodies, inherited, existing):
            return False
    return True


def class_names(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        yield node.name
    elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
        yield node.id
    elif isinstance(node, ast.alias):
        yield node.asname or node.name.split(".")[0]
    elif not isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        for child in ast.iter_child_nodes(node):
            yield from class_names(child)


def member_order(bases):
    chains = [list(base) for base in bases] + [[next(iter(base)) for base in bases]]
    while any(chains):
        for chain in chains:
            if chain and all(chain[0] not in other[1:] for other in chains):
                first = chain[0]
                break
        else:
            raise ValueError
        yield first
        for chain in chains:
            if chain and chain[0] == first:
                chain.pop(0)


def class_hierarchy(source, path, read, seen=()):
    if path in seen:
        return {}
    tree = ast.parse(source)
    known = {"object": (False, {("builtins", "object"): set()})}
    imported = {}
    modules = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for item in node.names:
                modules[item.asname or item.name] = item.name
                if item.name == "unittest":
                    for case in ("TestCase", "IsolatedAsyncioTestCase"):
                        known[f"{item.asname or item.name}.{case}"] = (True, {("unittest", case): set()})
        elif isinstance(node, ast.ImportFrom) and node.module:
            for item in node.names:
                name = item.asname or item.name
                if node.module == "unittest" and item.name in ("TestCase", "IsolatedAsyncioTestCase"):
                    known[name] = (True, {("unittest", item.name): set()})
                else:
                    imported[name] = (node.module, item.name)

    def resolve(base):
        if base in known:
            return known[base]
        prefix, _, original = base.rpartition(".")
        if base in imported:
            module, original = imported[base]
        elif prefix in modules:
            module = modules[prefix]
        else:
            return None
        relative = Path(*module.split(".")).with_suffix(".py")
        for candidate in dict.fromkeys((Path(path).parent / relative, relative)):
            data = read(candidate.as_posix())
            if data:
                parents = class_hierarchy(data, candidate.as_posix(), read, (*seen, path))
                known[base] = parents.get(original)
                return known[base]
        return None

    result = {}
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        bases = [resolve(ast.unparse(base)) for base in cls.bases]
        if None in bases:
            continue
        names = class_members(cls)
        parents = [order for _, order in bases]
        members = {owner: attrs for order in parents for owner, attrs in order.items()}
        order = {(path, cls.name): names}
        order.update((owner, members[owner]) for owner in member_order(parents))
        result[cls.name] = known[cls.name] = (any(is_test for is_test, _ in bases), order)
    return result


def class_members(cls):
    return {name for stmt in cls.body for name in class_names(stmt)}


def shadows_other_base(before, after, sources):
    old = {cls.name: class_members(cls) for cls in ast.parse(before).body if isinstance(cls, ast.ClassDef)}
    additions = {cls.name: class_members(cls) - old[cls.name] for cls in ast.parse(after).body
                 if isinstance(cls, ast.ClassDef) and cls.name in old}
    if not any(additions.values()):
        return False

    parents, children, members = {}, {}, {}
    for data in sources:
        for cls in ast.walk(ast.parse(data)):
            if not isinstance(cls, ast.ClassDef):
                continue
            members.setdefault(cls.name, set()).update(class_members(cls))
            for base in cls.bases:
                if not isinstance(base, (ast.Name, ast.Attribute)):
                    return True
                name = base.id if isinstance(base, ast.Name) else base.attr
                parents.setdefault(cls.name, set()).add(name)
                children.setdefault(name, set()).add(cls.name)

    def reachable(names, edges):
        seen = set()
        pending = list(names)
        while pending:
            name = pending.pop()
            if name not in seen:
                seen.add(name)
                pending.extend(edges.get(name, ()))
        return seen

    for name, added in additions.items():
        if not added:
            continue
        descendants = reachable(children.get(name, ()), children)
        bases = {base for child in descendants for base in parents[child] if base != name}
        for base in reachable(bases, parents):
            if base in ("object", "TestCase", "IsolatedAsyncioTestCase") and base not in members:
                continue
            if base not in members or added & members[base]:
                return True
    return False


def called_name(node):
    return getattr(node.func, "attr", getattr(node.func, "id", "")) if isinstance(node, ast.Call) else ""


def is_assertion(node):
    return isinstance(node, ast.Assert) or called_name(node).startswith("assert") or called_name(node) == "fail"


def functions(node, owner=()):
    for child in ast.iter_child_nodes(node):
        name = owner
        if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            name = (*owner, child.name)
            if not isinstance(child, ast.ClassDef):
                yield name, child
        yield from functions(child, name)


def outline(node):
    if isinstance(node, ast.Assert):
        return "assert"
    if is_assertion(node):
        return "assert", ast.dump(node.func)
    if isinstance(node, ast.AST):
        return type(node).__name__, *(outline(value) for _, value in ast.iter_fields(node))
    return tuple(map(outline, node)) if isinstance(node, list) else repr(node)


def content(node):
    return Counter((type(item).__name__, repr([value for _, value in ast.iter_fields(item)
                                               if not isinstance(value, (ast.AST, list))]))
                   for item in ast.walk(node))


def dumped(value):
    return [ast.dump(item) if isinstance(item, ast.AST) else item
            for item in (value if isinstance(value, list) else [value])]


def unwrapped(block):
    for node in block:
        if (isinstance(node, ast.With) and len(node.items) == 1 and node.items[0].optional_vars is None
                and called_name(node.items[0].context_expr) == "subTest"
                and sum(isinstance(item, (ast.Call, ast.NamedExpr)) for item in ast.walk(node.items[0])) == 1):
            yield from unwrapped(node.body)
        else:
            yield node


class Adjustment:
    def __init__(self, before, after):
        self.before, self.after = ast.parse(before), ast.parse(after)
        self.pairs, self.rewritten = [], []
        self.kept = self.same_node(self.before, self.after)

    def reason(self):
        if self.kept:
            return ""
        count = {owner: sum(map(is_assertion, ast.walk(node))) for owner, node in functions(self.after)}
        if any(sum(map(is_assertion, ast.walk(node))) > count.get(owner, 0) for owner, node in functions(self.before)):
            return "斷言減少"
        return "斷言以外的內容改變，無法確認斷言沒有減少"

    def same_node(self, old, new):
        if type(old) is not type(new):
            return False
        for field, value in ast.iter_fields(old):
            current = getattr(new, field)
            if field in ("body", "orelse", "finalbody", "handlers", "cases") and isinstance(value, list):
                if not self.same_block(value, current, isinstance(old, (ast.Module, ast.ClassDef))):
                    return False
            elif dumped(value) != dumped(current):
                if field == "iter" and isinstance(value, (ast.Tuple, ast.List)) and type(value) is type(current) \
                        and dumped(value.elts) == dumped(current.elts)[:len(value.elts)]:
                    continue
                if outline(old) != outline(new) and outline(value) != outline(current):
                    return False
                self.rewritten.append(old)
        if hasattr(old, "lineno"):
            self.pairs.append((old, new))
        return True

    def same_block(self, old, new, scope):
        old, new = list(unwrapped(old)), list(unwrapped(new))
        if scope:
            taken = {getattr(item, "name", getattr(item, "id", None)) for node in old for item in ast.walk(node)}
            new = [node for node in new if getattr(node, "name", None) in taken or not (
                isinstance(node, ast.ClassDef) or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test"))]
        if len(old) == len(new):
            return all(map(self.same_node, old, new))
        rest = iter(old)
        wanted = next(rest, None)
        for node in new:
            if wanted is not None and ast.dump(node) == ast.dump(wanted):
                self.same_node(wanted, node)
                wanted = next(rest, None)
            elif not isinstance(node, ast.Assert) and not (isinstance(node, ast.Expr) and is_assertion(node.value)):
                return False
        return wanted is None

    def located(self, line, side):
        inside = [pair for pair in self.pairs if pair[side].lineno <= line <= pair[side].end_lineno]
        return min(inside, key=lambda pair: pair[side].end_lineno - pair[side].lineno, default=None)

    def failing(self, before, after):
        if list(map(len, before)) != list(map(len, after)):
            return None
        found = [(self.located(old, 0), self.located(new, 1)) for old, new in zip(sum(before, []), sum(after, []))]
        if any(old is None or old is not new for old, new in found):
            return None
        return [old[0] for old, _ in found]

    def unconfirmed(self, failing, passing):
        partners = {id(old): new for old, new in self.pairs}
        for node in self.rewritten:
            if any(node is item for item in failing):
                continue
            owner = next((name for name, body in functions(self.before)
                          if any(item is node for item in ast.walk(body))), None)
            if owner not in passing or content(node) != content(partners[id(node)]):
                return True
        return False


def same_reasons(first, current, again):
    runs = [re.findall(r"\w+|\W", "\n".join(reasons)) for reasons in (first, current, again)]
    return len(set(map(len, runs))) == 1 and all(
        now == before or before != after for before, now, after in zip(*runs))


def changed_outcome(root, head, introduced, edits, box):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import accept

    runner = str(Path(__file__).resolve().with_name("lead_unittest.py"))
    with tempfile.TemporaryDirectory(dir=box) as directory:
        clone, tmp = Path(directory) / "repo", Path(directory) / "tmp"
        tmp.mkdir()
        accept.git_in(root, "clone", "--shared", "--no-checkout", "-q", str(Path(root).resolve()), str(clone))
        cache = {}
        history = accept.git_in(root, "rev-list", head).splitlines()

        def masked(match):
            return "*" if any(sha.startswith(match[0]) for sha in history) else match[0]

        def outcome(sha, key, attempt=1):
            path, owner, name = key
            if (sha, path, attempt) not in cache:
                accept.git_in(clone, "checkout", "-q", "--detach", "-f", sha)
                accept.git_in(clone, "clean", "-qfdx")
                result = accept.run_command([sys.executable, "-I", "-B", runner, path, "--reasons"], cwd=clone,
                                            extra={"TMPDIR": str(tmp)}, hermetic=True,
                                            timeout=accept.REPLAY_TIMEOUT)
                if result.returncode:
                    raise ValueError
                cache[sha, path, attempt] = json.loads(result.stdout)
            report = cache[sha, path, attempt]
            test = f"{Path(path).stem}.{owner}.{name}"
            found = report["tests"].get(test, report["module"] or ["未執行"])
            return ([re.sub(r"\b[0-9a-f]{7,64}\b", masked, reason) for reason in found],
                    report["places"].get(test, []))

        def changed(key, old, new, expected):
            actual = outcome(new, key)[0]
            if expected == actual:
                return ""
            if not expected:
                return f"新增的守門測試沒有通過（{key[2]}）"
            if not actual:
                return f"新測試改成通過（{key[2]}）"
            if not same_reasons(expected, actual, outcome(old, key, new)[0]):
                return f"新測試的失敗原因改變（{key[2]}）"
            return ""

        needed = {(sha, key) for key, (sha, role) in introduced.items() if role == "red"}
        needed.update((sha, key) for parent, child, _, keys in edits for key in keys for sha in (parent, child))
        for sha in reversed(history):
            for key in introduced:
                if (sha, key) in needed:
                    outcome(sha, key)
        for key, (sha, role) in introduced.items():
            reason = changed(key, sha, head, outcome(sha, key)[0] if role == "red" else [])
            if reason:
                return reason
        for parent, child, adjustment, keys in edits:
            failing, passing = [], set()
            for key in keys:
                expected, places = outcome(parent, key)
                reason = changed(key, parent, child, expected)
                if reason:
                    return f"{reason}（{child}）"
                found = adjustment.failing(places, outcome(child, key)[1])
                if found is None:
                    return f"新測試改由另一個斷言失敗（{key[2]}）（{child}）"
                failing.extend(found)
                if not expected:
                    passing.add(key[1:])
            if adjustment.unconfirmed(failing, passing):
                return f"改寫了失敗點以外的斷言，無法確認斷言沒有減少（{child}）"
    return ""


def round_tests(root, branch, prior, head, kind, box):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.PIPE)

    @functools.lru_cache(maxsize=None)
    def source(sha, path):
        entry = git("ls-tree", sha, "--", ":(literal)" + path)
        if not entry:
            return {}
        if not entry.startswith(b"100644 blob "):
            raise ValueError
        return {path: git("cat-file", "blob", entry.split()[2])}

    def test_sources(revision, path):
        parts = Path(path).parts
        directory = Path(*parts[:parts.index("tests") + 1])
        files = git("ls-tree", "-r", "--name-only", "-z", revision, "--", ":(literal)" + str(directory))
        for file in files.decode().split("\0")[:-1]:
            if file.endswith(".py"):
                yield source(revision, file)[file]

    def test_bases(files, path, revision):
        if not files:
            return {}
        hierarchy = class_hierarchy(files[path], path, lambda p: source(revision, p).get(p))
        return {name: {attr: owner for owner in reversed(order) for attr in order[owner]}
                for name, (is_test, order) in hierarchy.items() if is_test}

    def tests(revision, path):
        files = source(revision, path)
        bases = test_bases(files, path, revision)
        return files, bases, inventory(files, files, bases)[0]

    def only_adds(start, end, path):
        before, inherited, old = tests(start, path)
        after, updated, new = tests(end, path)
        return (all(members.items() <= updated.get(name, {}).items() for name, members in inherited.items())
                and old <= new and (not before or allowed_edits(before, after, before, old, inherited)))

    if not prior or not head or prior == head:
        return False, ""
    parent, introduced, edits, adjusted = prior, {}, [], False
    for line in git("rev-list", "--reverse", "--parents", f"{prior}..{head}").decode().splitlines():
        sha, *parents = line.split()
        role = kind(git("log", "-1", "--format=%B", sha).decode())
        if parents != [parent] or role not in ("red", "premise"):
            return False, ""
        adjusted |= role == "premise"
        paths = git("diff", "--no-renames", "--name-only", "-z", parent, sha).decode().split("\0")[:-1]
        if not paths:
            return False, ""
        for path in paths:
            if gated(path) or "tests" not in Path(path).parts[:-1] or not Path(path).match("test_*.py"):
                return False, ""
            before, after = source(parent, path), source(sha, path)
            if not after:
                return False, "" if source(prior, path) else f"刪除本輪新增的測試檔（{sha}）"
            if not only_adds(prior, sha, path):
                return False, ""
            if before and shadows_other_base(before[path], after[path], test_sources(parent, path)):
                return False, ""
            old, new = tests(parent, path)[2], tests(sha, path)[2]
            try:
                extends = only_adds(parent, sha, path)
            except ValueError:
                extends = False
            if role == "red" and not (extends and old < new):
                return False, f"紅燈提交沒有新增測試，或修改了本輪新增的測試（{sha}）"
            if not extends:
                if old - new:
                    return False, f"刪除本輪新增的測試（{sha}）"
                adjustment = Adjustment(before[path], after[path])
                if not adjustment.kept:
                    return False, f"{adjustment.reason()}（{sha}）"
                edits.append((parent, sha, adjustment, [key for key in introduced if key[0] == path]))
            introduced.update(dict.fromkeys(new - old, (sha, role)))
        parent = sha
    if adjusted:
        if not introduced:
            return False, ""
        reason = changed_outcome(root, head, introduced, edits, box)
        if reason:
            return False, reason
    return (parent == head and git("branch", "--show-current").decode().strip() == branch
            and not git("status", "--porcelain") and git("rev-parse", "HEAD").decode().strip() == head), ""


def gated(name):
    parts = Path(name).parts
    return bool(set(parts) & {".github", ".claude", ".git", ".githooks", "CODEOWNERS", "conftest.py",
                              "pyproject.toml", "tox.ini", "setup.cfg", "pytest.ini", ".coveragerc",
                              "policy.default.toml", ".gitlab-ci.yml"})


def verify_results(root, tests, tmp=None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import accept

    runner = str(Path(__file__).resolve().with_name("lead_unittest.py"))
    for path in sorted({file for file, _, _ in tests}):
        expected = sorted(f"{Path(path).stem}.{owner}.{name}" for file, owner, name in tests if file == path)

        def run(*options):
            return accept.run_command([sys.executable, "-I", "-B", runner, path, *options], cwd=root,
                                      extra={"TMPDIR": tmp} if tmp else {}, hermetic=True,
                                      timeout=accept.REPLAY_TIMEOUT)

        result = run()
        if result.returncode or json.loads(result.stdout) != expected:
            report = run("--reasons")
            found = json.loads(report.stdout) if not report.returncode else dict(tests={}, module=[])
            failed = [name for name in expected if found["tests"].get(name, found["module"] or ["未執行"])]
            names = "、".join(name.rpartition(".")[2] for name in failed) or "探索到的案例"
            raise Unverified(f"{path} {names}：執行結果不符，未全部通過或有略過")


def skip_calls(body, source):
    helpers = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, lead_inputs.FUNCTIONS):
            helpers.setdefault(node.name, []).append(node)

    def defined(call):
        func = call.func
        direct = isinstance(func, ast.Name) or isinstance(func, ast.Attribute) and (
            isinstance(func.value, ast.Name) and func.value.id in ("self", "cls"))
        return helpers.get(called_name(call), []) if direct else []

    def skips(node, seen):
        if not isinstance(node, ast.Call):
            name = getattr(node, "attr", getattr(node, "id", ""))
            return name not in helpers and name.lower() in ("skip", "skipif", "skiptest", "skipunless")
        found = defined(node)
        if not found:
            return called_name(node).lower().startswith("skip")
        return any(skips(item, (*seen, helper)) for helper in found if helper not in seen for item in ast.walk(helper))

    return sum(called_name(node).lower().startswith("skip") and skips(node, ())
               for item in body for node in ast.walk(item))


def outside_methods(before, after):
    kept = {ast.dump(node) for node in ast.walk(ast.parse(after)) if isinstance(node, ast.stmt)}
    for node in ast.parse(before).body:
        for item in node.body if isinstance(node, ast.ClassDef) else [node]:
            if ast.dump(item) not in kept and not getattr(item, "name", "").startswith("test"):
                return getattr(item, "name", "") or lead_inputs.short(item)
    return "新增內容或類別宣告"


def inspected(before, after):
    normal, inputs, problems = dict(after), [], []
    for path in sorted(before.keys() | after.keys()):
        if before.get(path) == after.get(path) or not Path(path).match("test_*.py"):
            continue

        def problem(key, case, reason):
            problems.append((key, f"{path} {case or '模組層級'}：{reason}"))

        if path not in after:
            problem("test_count", "全部案例", "刪除測試檔")
            continue
        try:
            new, _, ignored = inventory(after, [path])
            old, original, skips = inventory(before, [path] if path in before else [])
            found = []
            if path in before:
                normal[path], changes, found = lead_inputs.compare(before[path], after[path])
                inputs.extend(dict(change, file=path) for change in changes)
            updated = inventory(normal, [path])[1]
            kept = allowed_edits(before, normal, [path], old)
        except (ValueError, SyntaxError) as exc:
            raise Unverified(f"{path}：測試結構無法判讀") from exc
        for key, case, reason in found:
            problem(key, case, reason)
        named = {name for _, case, _ in found for name in case.split("、")}
        for key, body in original.items():
            if key not in new:
                problem("test_count", key[2], "刪除案例")
                continue
            added = skip_calls(updated[key], normal[path]) > skip_calls(body, before[path])
            if added or any(item[0] == key for item in ignored - skips):
                problem("skip", key[2], "新增略過")
            if key[2] not in named and not preserves_block(body, updated[key]):
                count = [sum(is_assertion(node) for item in block for node in ast.walk(item))
                         for block in (body, updated[key])]
                problem("assertions", key[2], "斷言減少" if count[1] < count[0] else "既有敘述改變，無法確認斷言保留")
        if not kept and not any(text.startswith(f"{path} ") for _, text in problems):
            problem("tests_only", "", f"測試方法以外的內容改變（{outside_methods(before.get(path, b''), normal[path])}）")
    return normal, inputs, problems


def evaluate(category, before, after, evidence, verify, inputs=None):
    checks = {}

    def check(key, passed, detail=""):
        checks[key] = dict(command=f"lead_decision.py --category {category} ({key})",
                           result=("通過" if passed else "拒絕") + detail, passed=bool(passed))

    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    paths = set(before) | set(after) if category == "stash_builder" else changed
    scope = evidence["scope"]
    writes = evidence["external_writes"]
    check("scope", paths and isinstance(scope, list) and paths <= set(scope), f"（{len(paths)} 個檔案）")
    check("gates", not any(map(gated, paths)))
    check("reversible", evidence["reversible"] is True)
    check("external_writes", isinstance(writes, list) and set(writes) <= {"push", "comment"})
    if category == "stash_builder":
        issue = evidence["issue"]
        check("worktree", type(issue) is int and issue > 0 and type(evidence["worktree_issue"]) is int
              and issue == evidence["worktree_issue"])
        check("restore", before == after)
        check("no_push", evidence["pushed_uncommitted"] is False and "push" not in writes)
    elif category == "strengthen_tests":
        normal, changes, problems = inspected(before, after)
        if inputs is not None:
            inputs.extend(changes)
        located = {}
        for key, text in problems:
            located[key] = located.get(key, "") + f"；{text}"
        old, original, skips = inventory(before, before.keys() & paths)
        new, updated, ignored = inventory(normal, normal.keys() & paths)
        check("tests_only", before.keys() <= after.keys() and all(
            "tests" in Path(p).parts[:-1] and Path(p).match("test_*.py") for p in paths)
            and allowed_edits(before, normal, paths, old), located.get("tests_only", ""))
        check("test_count", new and old <= new and "test_count" not in located,
              f"（{old.total()} → {new.total()}）{located.get('test_count', '')}")
        preserved = sum(key in updated and preserves_block(body, updated[key]) for key, body in original.items())
        check("assertions", preserved == len(original) and "assertions" not in located,
              f"（保留敘述順序與區塊 {preserved}/{len(original)} 個方法）{located.get('assertions', '')}")
        check("skip", ignored <= skips and "skip" not in located, located.get("skip", ""))
        names, replay = evidence["red_names"], evidence["replay"]
        current, _, _ = inventory(after, [p for p in after if Path(p).match("test_*.py")])
        runnable = {name for _, _, name in current}
        check("red_names", isinstance(names, list) and names and set(names) <= runnable)
        check("replay", isinstance(replay, dict) and replay.get("green") is True
              and isinstance(replay.get("red"), list) and set(names) <= set(replay["red"]) <= runnable,
              "（accept.py --replay）")
        if all(item["passed"] for item in checks.values()):
            if {file for file, _, _ in new} != paths or {file for file, _, _ in old} != paths & before.keys():
                raise ValueError
            verify(old, new)
    else:
        raise ValueError
    return checks


def verified_change(args, inputs):
    tools = Path(__file__).resolve().parents[1] / "tools"
    sys.path.insert(0, str(tools))
    import accept
    from red_message import summary_names
    from replay_config import dispatched_config

    def git(*cmd):
        return accept.git_in(args.worktree, *cmd)

    def moved():
        entries = git("status", "--porcelain", "-z", "--no-renames").split("\0")[:-1]
        if entries:
            return "工作樹有變動的檔案：" + "、".join(entry[3:] for entry in entries)
        if git("branch", "--show-current") != args.branch or git("rev-parse", "HEAD") != head:
            return "分支或 HEAD 已變動"
        return ""

    def rejected(key, sha, reason):
        return {key: dict(command=f"git show --stat {sha}", result=f"{reason}（{sha}）", passed=False)}

    if args.category != "strengthen_tests" or not args.branch or not args.base or not args.box:
        raise ValueError
    head = git("rev-parse", "HEAD")
    ref = f"{args.prior}^{{commit}}" if args.prior else f"refs/remotes/origin/{args.branch}^{{commit}}"
    try:
        prior = git("rev-parse", "--verify", ref)
    except ValueError:
        return rejected("prior", head, "找不到指定起點" if args.prior else "找不到遠端分支")
    if not args.prior and args.pr_head and args.pr_head != prior:
        return rejected("pr_head", prior, "PR HEAD 與遠端分支不符")
    if git("branch", "--show-current") != args.branch:
        return rejected("branch", head, "目前分支與指定分支不符")
    if changed := moved():
        return rejected("worktree", head, changed)
    if prior == head:
        return rejected("prior", head, "起點等於 HEAD，沒有新提交")
    try:
        ancestor = git("merge-base", prior, head)
    except ValueError:
        return rejected("ancestor", prior, f"無法確認起點與 HEAD {head} 的共同祖先")
    if ancestor != prior:
        return rejected("ancestor", prior, f"起點不是 HEAD {head} 的祖先")
    try:
        base = git("rev-parse", "--verify", f"{args.base}^{{commit}}")
    except ValueError:
        return rejected("base", head, "找不到基底提交")
    scope = git("diff", "--no-renames", "--name-only", f"{base}...{prior}").splitlines()
    paths = git("diff", "--no-renames", "--name-only", prior, head).splitlines()
    commits = git("rev-list", "--reverse", f"{prior}..{head}").splitlines()
    for sha in commits:
        if len(git("rev-list", "--parents", "-1", sha).split()) != 2:
            return rejected("scope", sha, "不是單一父提交")
        files = git("diff", "--no-renames", "--name-only", sha + "^", sha).splitlines()
        if any(gated(p) or "tests" not in Path(p).parts[:-1] or not Path(p).match("test_*.py") for p in files):
            return rejected("scope", sha, "超出測試檔範圍")
        if not set(files) <= set(paths) & set(scope):
            return rejected("scope", sha, "測試檔在起點之前不屬於這個 PR，或變更後又還原")
    if not paths:
        return rejected("scope", head, "沒有變更")

    def contents(sha):
        result = {}
        for path in scope:
            if path not in paths and not Path(path).match("test_*.py"):
                continue
            entry = git("ls-tree", sha, "--", ":(literal)" + path)
            if not entry:
                continue
            if not entry.startswith("100644 blob "):
                raise ValueError
            result[path] = subprocess.check_output(["git", "cat-file", "blob", entry.split()[2]], cwd=args.worktree)
        return result

    try:
        before, after = contents(prior), contents(head)
    except ValueError:
        return rejected("tests_only", head, "測試檔格式不符")
    if set(paths) != {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}:
        return rejected("scope", head, "檔案內容與變更範圍不符")

    @functools.lru_cache(maxsize=None)
    def examined(sha):
        try:
            return inspected(before, contents(sha))[1:]
        except Unverified as exc:
            return [], [("tests_only", str(exc))]
        except ValueError:
            return [], []

    def first(index, item):
        return next((sha for sha in commits if item in examined(sha)[index]), head)

    weakened = {}
    for key, text in examined(head)[1]:
        sha = first(1, (key, text))
        weakened.setdefault(key, []).append(f"{text}（{sha}）")
    if weakened:
        return {key: dict(command=f"git diff {prior} {head}", result="拒絕；" + "；".join(texts), passed=False)
                for key, texts in weakened.items()}
    try:
        config = dispatched_config(args.box, args.worktree)
        if config:
            accept.configured_command(config)
            os.environ["HERDR_TRACKS_CONFIG"] = config
    except (OSError, ValueError):
        return rejected("replay", head, "無法讀取派工紀錄或重播設定檔")
    try:
        pairs, _, _ = accept.replay_pairs(args.worktree, base, head)
    except ValueError:
        return rejected("replay", head, "無法建立重播配對")
    paired = {red for red, _, ordered in pairs if ordered}
    named = {}
    for sha in git("rev-list", f"{base}..{head}").splitlines():
        message = git("log", "-1", "--format=%B", sha)
        if accept.commit_lint.kind(message) == "red":
            failures = summary_names(message)
            if sha not in paired:
                return rejected("replay", sha, "紅燈缺少配對綠燈")
            if not failures:
                return rejected("red_names", sha, "缺少失敗測試名稱")
            named[sha] = failures

    def replayed(output):
        return re.findall(r"^紅 ([0-9a-f]+) 綠 ([0-9a-f]+)(?:（附diff）)?：(通過|不通過|已由 premise 撤回)", output, re.M)

    cmd = [sys.executable, "-I", str(tools / "accept.py"), "--replay", "--worktree", args.worktree,
           "--branch", args.branch, "--base", base, "--box", args.box, "--head", head]
    if config:
        cmd.extend(["--config", config])
    try:
        output = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as exc:
        active = [pair for pair in replayed(exc.output) if not pair[2].startswith("已由")]
        broken = [f"紅 {red} 綠 {green}" for red, green, result in active if result == "不通過"]
        if not broken:
            return rejected("replay", head, "重播失敗，沒有可列出的配對")
        return rejected("replay", head, f"重播不通過：預期 {len(active)} 組通過，實際 {len(active) - len(broken)} 組，"
                                        f"不通過的是{'、'.join(broken)}")
    active = [red for red, _, result in replayed(output) if result == "通過"]
    names = [name for sha, failures in named.items() if any(sha.startswith(red) for red in active) for name in failures]
    seen = [name for group in re.findall(r"^  紅燈原因：符合（([^）]+)）$", output, re.M)
            for name in group.split("、")]

    def verify(old, new):
        with tempfile.TemporaryDirectory(dir=args.box) as directory:
            for sha, tests in ((prior, old), (head, new)):
                clone = str(Path(directory) / sha)
                git("clone", "--shared", "--no-checkout", "-q", str(Path(args.worktree).resolve()), clone)
                accept.git_in(clone, "checkout", "-q", "--detach", sha)
                try:
                    verify_results(clone, tests, directory)
                except Unverified as exc:
                    raise Unverified(str(exc), sha) from exc

    if changed := moved():
        return rejected("replay", head, changed)
    evidence = dict(scope=scope, reversible=git("merge-base", prior, head) == prior,
                    external_writes=["comment"], red_names=names, replay=dict(red=seen, green=True))
    try:
        checks = evaluate(args.category, before, after, evidence, verify, inputs)
    except Unverified as exc:
        return rejected("replay", exc.args[-1], exc.args[0])
    except (ValueError, SyntaxError, subprocess.SubprocessError):
        return rejected("tests_only", head, "無法完成測試結構與執行結果的檢查")
    for change in inputs:
        change["commit"] = first(0, change)
    failed = {key for key, item in checks.items() if not item["passed"]}
    for sha in commits:
        if not failed:
            break
        try:
            partial = checks if sha == head else evaluate(
                args.category, before, contents(sha), evidence, lambda old, new: None)
        except (ValueError, SyntaxError):
            return rejected("tests_only", sha, "測試結構不符")
        for key in list(failed):
            if not partial[key]["passed"]:
                checks[key]["result"] += f"（{sha}）"
                failed.remove(key)
    if changed := moved():
        return rejected("reversible", head, changed)
    for key, item in checks.items():
        item["command"] = f"lead_decision.py --category {args.category} --worktree <workdir> --branch {args.branch} --base {base} --box <box>"
    checks["external_writes"]["result"] += "（只授權 issue 留言）"
    checks["reversible"]["command"] = f"git merge-base {prior} {head}"
    checks["scope"]["command"] = f"git diff --name-only {prior} {head}（範圍 {base}...{prior}）"
    checks["replay"]["command"] = f"accept.py --replay --base {base} --head {head}"
    if all(item["passed"] for item in checks.values()):
        checks["replay"]["command"] += f"（{prior} 與 {head} 分別執行 python3 -I -B lead_unittest.py <測試檔>）"
        checks["replay"]["result"] += f"（{len(active)} 組，{len(paths)} 個變更檔的測試識別碼與通過紀錄相符）"
    return checks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--category", required=True)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--after", type=Path)
    parser.add_argument("--worktree")
    parser.add_argument("--branch")
    parser.add_argument("--prior")
    parser.add_argument("--pr-head")
    parser.add_argument("--base")
    parser.add_argument("--box")
    args = parser.parse_args()
    inputs = []
    try:
        if args.worktree:
            checks = verified_change(args, inputs)
        elif args.before and args.after:
            def verify(old, new):
                verify_results(args.before, old)
                verify_results(args.after, new)

            checks = evaluate(args.category, snapshot(args.before), snapshot(args.after), json.load(sys.stdin),
                              verify, inputs)
        else:
            raise ValueError
    except Unverified as exc:
        checks = {"tests_only": dict(command="lead_decision.py", result=f"拒絕；{exc.args[0]}", passed=False)}
    except (ValueError, TypeError, KeyError, SyntaxError, OSError, RecursionError, subprocess.SubprocessError):
        checks = {"input": dict(command="lead_decision.py", result="證據不足或格式錯誤", passed=False)}
    allowed = all(item["passed"] for item in checks.values())
    report = dict(category=args.category, allowed=allowed, checks=checks)
    if allowed and inputs:
        report["inputs"] = inputs
    print(json.dumps(report, ensure_ascii=False))
    return 0 if allowed else 1


if __name__ == "__main__":
    sys.exit(main())
