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


def asserting_names(tree):
    calls = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            calls.setdefault(node.name, set()).update(
                "assert" if isinstance(item, ast.Assert) else called_name(item) for item in ast.walk(node))
    found = set()
    while True:
        names = {name for name, used in calls.items()
                 if any(item.startswith("assert") or item == "fail" or item in found for item in used)}
        if names == found:
            return found
        found = names


def is_assertion(node, helpers):
    name = "assert" if isinstance(node, ast.Assert) else called_name(node)
    return name.startswith("assert") or name == "fail" or name in helpers


def is_exit(node):
    return (isinstance(node, (ast.Return, ast.Raise, ast.Break, ast.Continue))
            or called_name(node) == "skipTest")


def literal_rows(node):
    return (isinstance(node, (ast.For, ast.AsyncFor)) and isinstance(node.iter, (ast.Tuple, ast.List))
            and not any(isinstance(item, ast.Starred) for item in node.iter.elts))


def words(*nodes):
    found = {item.name if isinstance(item, ast.alias) else getattr(item, "attr", getattr(item, "id", None))
             for node in nodes for item in ast.walk(node)}
    return found - {None, "self", "cls"}


def functions(node, owner=()):
    for child in ast.iter_child_nodes(node):
        name = owner
        if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            name = (*owner, child.name)
            if not isinstance(child, ast.ClassDef):
                yield name, child
        yield from functions(child, name)


def fragments(node):
    for item in ast.walk(node):
        if isinstance(item, (ast.For, ast.AsyncFor)):
            yield item.target, item.iter
        elif isinstance(item, (ast.With, ast.AsyncWith)):
            yield tuple(item.items)
        elif isinstance(item, ast.NamedExpr) or (
                isinstance(item, ast.stmt) and not hasattr(item, "body") and not isinstance(item, ast.Match)):
            yield (item,)


def controls(function, helpers):
    for node in ast.walk(function):
        if not any(is_assertion(item, helpers) or is_exit(item) for item in ast.walk(node)):
            continue
        if isinstance(node, (ast.For, ast.AsyncFor)) and not literal_rows(node):
            yield (node.iter,)
        elif isinstance(node, (ast.While, ast.If, ast.IfExp)):
            yield (node.test,)
        elif isinstance(node, ast.BoolOp):
            reached = [index for index, value in enumerate(node.values)
                       if any(is_assertion(item, helpers) for item in ast.walk(value))]
            if reached and reached[-1]:
                yield (*node.values[:reached[-1]], node.op)
        elif isinstance(node, ast.Match):
            yield (node.subject, *(part for case in node.cases for part in (case.pattern, case.guard) if part))
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            yield tuple(node.generators)


def joined(trees):
    return ast.Module(body=[ast.ClassDef(name=path, bases=[], keywords=[], body=tree.body, decorator_list=[])
                            for path, tree in trees.items()], type_ignores=[])


def control_flow(tree, helpers):
    defined = dict(functions(tree))
    joined_modules = {Path(node.name).stem for node in tree.body}
    imported = {item.asname or item.name.split(".")[0] for node in ast.walk(tree)
                if isinstance(node, (ast.Import, ast.ImportFrom))
                and (getattr(node, "module", None) or "").split(".")[-1] not in joined_modules
                for item in node.names}
    setups = [node for name, node in defined.items() if name[-1].lower().endswith(("setup", "setupclass", "setupmodule"))]
    inside = {id(item) for node in defined.values() for item in ast.walk(node)}
    shared = [part for part in fragments(tree) if id(part[0]) not in inside]
    shared.extend(part for node in setups for part in fragments(node))
    flows = {owner: {} for owner in defined}
    known = {owner: set() for owner in defined}
    pending = []

    def record(owner, parts):
        key = tuple(map(id, parts))
        if key not in flows[owner]:
            flows[owner][key] = "".join(map(ast.dump, parts))
            pending.append((owner, words(*parts)))

    def affects(parts, names):
        for part in parts:
            for item in ast.walk(part):
                if isinstance(getattr(item, "ctx", None), (ast.Store, ast.Del)) and names & words(item):
                    return True
                if isinstance(item, ast.alias) and (item.asname or item.name.split(".")[0]) in names:
                    return True
                if (isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute)
                        and names & words(item.func.value) - imported):
                    return True
            if (isinstance(part, ast.Expr) and not any(is_assertion(item, helpers) for item in ast.walk(part))
                    and names & words(part) - imported):
                return True
        return False

    for owner, node in defined.items():
        for parts in controls(node, helpers):
            record(owner, parts)
    while pending:
        owner, names = pending.pop()
        names -= known[owner]
        known[owner] |= names
        node = defined[owner]
        for parts in (*fragments(node), *shared):
            if affects(parts, names):
                record(owner, parts)
        for other, definition in defined.items():
            if other != owner and other[-1] in names:
                record(owner, (definition,))
        if names & {item.arg for item in ast.walk(node.args) if isinstance(item, ast.arg)}:
            for caller, body in defined.items():
                for call in ast.walk(body):
                    if called_name(call) == owner[-1]:
                        record(caller, (call,))
    return {owner: Counter(found.values()) for owner, found in flows.items()}


def assertion_counts(tree, helpers):
    branches = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.Match, ast.IfExp, ast.Lambda,
                ast.BoolOp, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
    asserts, exits = {}, {}

    def visit(node, owner, blocks, times):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, (*owner, child.name), (), 1)
                continue
            if is_assertion(child, helpers):
                asserts.setdefault(owner, Counter())[called_name(child) or "assert", blocks] += times
            if is_exit(child):
                exits[owner] = exits.get(owner, 0) + 1
            loop = len(child.iter.elts) if literal_rows(child) else 1
            visit(child, owner, (*blocks, type(child).__name__) if isinstance(child, branches) else blocks,
                  times * loop)

    visit(tree, (), (), 1)
    return asserts, exits


def weakened(before, after, touched):
    old_helpers, new_helpers = asserting_names(joined(before)), asserting_names(joined(after))
    before, after = (joined({path: tree for path, tree in trees.items() if path in touched})
                     for trees in (before, after))
    old, old_exits = assertion_counts(before, old_helpers)
    new, new_exits = assertion_counts(after, new_helpers)
    if any(not counts <= new.get(owner, Counter()) for owner, counts in old.items()):
        return "斷言減少或移入條件區塊"
    if any(new_exits.get(owner, 0) > old_exits.get(owner, 0) for owner in old):
        return "新增提前結束或略過迴圈的敘述，無法確認斷言次數"
    flow = control_flow(after, new_helpers)
    if any(parts and parts != flow.get(owner) for owner, parts in control_flow(before, old_helpers).items()):
        return "迴圈或條件的控制內容改變，無法確認斷言次數"
    return ""


def same_reasons(first, current, again):
    runs = [re.findall(r"\w+|\W", "\n".join(reasons)) for reasons in (first, current, again)]
    return len(set(map(len, runs))) == 1 and all(
        now == before or before != after for before, now, after in zip(*runs))


def around(source, line):
    tree = ast.parse(source)
    inside = [node for _, node in functions(tree) if node.lineno <= line <= node.end_lineno]
    function = max(inside, key=lambda node: node.lineno, default=tree)
    placed = [(getattr(parts[0], "context_expr", parts[0]), parts) for parts in fragments(function)]
    placed.sort(key=lambda item: (item[0].lineno, item[0].col_offset))
    found = ["".join(map(ast.dump, parts)) for _, parts in placed]
    reached = sum(node.lineno <= line for node, _ in placed)
    return found[:reached], found[reached:]


def only_inserts(before, after):
    rest = iter(after)
    return all(item in rest for item in before)


def same_place(before, after, test):
    old, new = before["places"].get(test, []), after["places"].get(test, [])
    if not old or list(map(len, old)) != list(map(len, new)) or not all(old):
        return False
    for first, second in zip(sum(old, []), sum(new, [])):
        (kept, later), (current, following) = around(before["source"], first), around(after["source"], second)
        if not kept or kept[-1:] != current[-1:]:
            return False
        if not only_inserts(kept, current) or not only_inserts(later, following):
            return False
    return True


def changed_outcome(root, head, introduced, edited, box):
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
                    report["asserts"].get(test, 0))

        before = {key: outcome(sha, key) if role == "red" or key[0] in edited else ([], 0)
                  for key, (sha, role) in introduced.items()}
        for key, (sha, role) in introduced.items():
            expected, count = before[key]
            actual, current = outcome(head, key)
            if role == "premise":
                expected = []
            if expected != actual:
                if not expected:
                    return f"新增的守門測試沒有通過（{key[2]}）"
                if not actual:
                    return f"新測試改成通過（{key[2]}）"
                if not same_reasons(expected, actual, outcome(sha, key, 2)[0]):
                    return f"新測試的失敗原因改變（{key[2]}）"
            if key[0] in edited and current < count:
                return f"實際執行的斷言減少（{key[2]}）"
            test = f"{Path(key[0]).stem}.{key[1]}.{key[2]}"
            if key[0] in edited and expected and current != count and not same_place(
                    cache[sha, key[0], 1], cache[head, key[0], 1], test):
                return f"新測試改由另一個斷言失敗（{key[2]}）"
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

    def with_imports(revision, path):
        trees, pending = {}, [path]
        while pending:
            current = pending.pop()
            if current in trees or "tests" not in Path(current).parts[:-1]:
                continue
            try:
                data = source(revision, current).get(current)
            except ValueError:
                continue
            if data is None:
                continue
            trees[current] = ast.parse(data)
            for node in ast.walk(trees[current]):
                modules = [node.module] if isinstance(node, ast.ImportFrom) else []
                if isinstance(node, ast.Import) or modules == [None]:
                    modules = [item.name for item in node.names]
                for module in modules:
                    relative = Path(*module.split(".")).with_suffix(".py")
                    pending.extend(((Path(current).parent / relative).as_posix(), relative.as_posix()))
        return trees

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
    parent, introduced, touched, edited, adjusted = prior, {}, set(), set(), False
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
                touched.add(path)
                for target in sorted({path} | {key[0] for key in introduced}):
                    trees = with_imports(parent, target), with_imports(sha, target)
                    if path not in trees[0].keys() | trees[1].keys() or target not in trees[0]:
                        continue
                    reason = weakened(*trees, touched | {target})
                    if reason:
                        return False, f"{reason}（{sha}）"
                    edited.add(target)
            touched.add(path)
            introduced.update(dict.fromkeys(new - old, (sha, role)))
        parent = sha
    if adjusted:
        if not introduced:
            return False, ""
        reason = changed_outcome(root, head, introduced, edited, box)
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
        result = accept.run_command([sys.executable, "-I", "-B", runner, path], cwd=root,
                                    extra={"TMPDIR": tmp} if tmp else {}, hermetic=True,
                                    timeout=accept.REPLAY_TIMEOUT)
        if result.returncode or json.loads(result.stdout) != expected:
            raise ValueError


def evaluate(category, before, after, evidence, verify):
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
        old, original, skips = inventory(before, before.keys() & paths)
        new, updated, ignored = inventory(after, after.keys() & paths)
        check("tests_only", before.keys() <= after.keys() and all(
            "tests" in Path(p).parts[:-1] and Path(p).match("test_*.py") for p in paths)
            and allowed_edits(before, after, paths, old))
        check("test_count", new and old <= new, f"（{old.total()} → {new.total()}）")
        preserved = sum(key in updated and preserves_block(body, updated[key]) for key, body in original.items())
        check("assertions", preserved == len(original), f"（保留敘述順序與區塊 {preserved}/{len(original)} 個方法）")
        check("skip", ignored <= skips)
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


def verified_change(args):
    tools = Path(__file__).resolve().parents[1] / "tools"
    sys.path.insert(0, str(tools))
    import accept
    from red_message import summary_names
    from replay_config import dispatched_config

    def git(*cmd):
        return accept.git_in(args.worktree, *cmd)

    def clean():
        return (git("branch", "--show-current") == args.branch and not git("status", "--porcelain")
                and git("rev-parse", "HEAD") == head)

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
    if git("status", "--porcelain") or git("rev-parse", "HEAD") != head:
        return rejected("worktree", head, "工作樹不乾淨或 HEAD 已變動")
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
    names = []
    for sha in git("rev-list", f"{base}..{head}").splitlines():
        message = git("log", "-1", "--format=%B", sha)
        if accept.commit_lint.kind(message) == "red":
            failures = summary_names(message)
            if sha not in paired:
                return rejected("replay", sha, "紅燈缺少配對綠燈")
            if not failures:
                return rejected("red_names", sha, "缺少失敗測試名稱")
            names.extend(failures)
    cmd = [sys.executable, "-I", str(tools / "accept.py"), "--replay", "--worktree", args.worktree,
           "--branch", args.branch, "--base", base, "--box", args.box, "--head", head]
    if config:
        cmd.extend(["--config", config])
    try:
        output = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError:
        return rejected("replay", head, "重播失敗")
    seen = [name for group in re.findall(r"^  紅燈原因：符合（([^）]+)）$", output, re.M)
            for name in group.split("、")]

    def verify(old, new):
        with tempfile.TemporaryDirectory(dir=args.box) as directory:
            for sha, tests in ((prior, old), (head, new)):
                clone = str(Path(directory) / sha)
                git("clone", "--shared", "--no-checkout", "-q", str(Path(args.worktree).resolve()), clone)
                accept.git_in(clone, "checkout", "-q", "--detach", sha)
                verify_results(clone, tests, directory)

    if not clean() or len(re.findall(r"^  紅燈原因：符合", output, re.M)) != len(pairs):
        return rejected("replay", head, "工作樹變動或重播數量不符")
    evidence = dict(scope=scope, reversible=git("merge-base", prior, head) == prior,
                    external_writes=["comment"], red_names=names, replay=dict(red=seen, green=True))
    try:
        checks = evaluate(args.category, before, after, evidence, verify)
    except (ValueError, SyntaxError, subprocess.SubprocessError):
        return rejected("tests_only", head, "測試結構或執行結果不符")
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
    if not clean():
        return rejected("reversible", head, "工作樹已變動")
    for key, item in checks.items():
        item["command"] = f"lead_decision.py --category {args.category} --worktree <workdir> --branch {args.branch} --base {base} --box <box>"
    checks["external_writes"]["result"] += "（只授權 issue 留言）"
    checks["reversible"]["command"] = f"git merge-base {prior} {head}"
    checks["scope"]["command"] = f"git diff --name-only {prior} {head}（範圍 {base}...{prior}）"
    checks["replay"]["command"] = f"accept.py --replay --base {base} --head {head}"
    if all(item["passed"] for item in checks.values()):
        checks["replay"]["command"] += f"（{prior} 與 {head} 分別執行 python3 -I -B lead_unittest.py <測試檔>）"
        checks["replay"]["result"] += f"（{len(pairs)} 組，{len(paths)} 個變更檔的測試識別碼與通過紀錄相符）"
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
    try:
        if args.worktree:
            checks = verified_change(args)
        elif args.before and args.after:
            def verify(old, new):
                verify_results(args.before, old)
                verify_results(args.after, new)

            checks = evaluate(args.category, snapshot(args.before), snapshot(args.after), json.load(sys.stdin), verify)
        else:
            raise ValueError
    except (ValueError, TypeError, KeyError, SyntaxError, OSError, RecursionError, subprocess.SubprocessError):
        checks = {"input": dict(command="lead_decision.py", result="證據不足或格式錯誤", passed=False)}
    allowed = all(item["passed"] for item in checks.values())
    print(json.dumps(dict(category=args.category, allowed=allowed, checks=checks), ensure_ascii=False))
    return 0 if allowed else 1


if __name__ == "__main__":
    sys.exit(main())
