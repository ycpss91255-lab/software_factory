import ast
import builtins
from difflib import SequenceMatcher
import re
import sys

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SEQUENCES = (ast.List, ast.Tuple, ast.Set)
RUNNERS = {"asyncio", "importlib", "runpy", "subprocess", "unittest"}
MUTATORS = {"add", "append", "extend", "insert", "setdefault", "update"}
PLAIN_METHODS = {name for kind in (str, bytes, list, dict, set, tuple) for name in dir(kind)}
RAISES = {"assertRaises": 2, "assertWarns": 2, "assertRaisesRegex": 3, "assertWarnsRegex": 3}
JUDGES = re.compile(r"_*(assert|check|ensure|expect|fail|must|should|verify)", re.I)
ANY = object()
KEY = object()


def literal(node):
    try:
        ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False
    return True


def parts(node):
    if isinstance(node, SEQUENCES):
        return node.elts
    if isinstance(node, ast.Dict):
        return [*node.keys, *node.values]
    return node.values


def fixed_parts(node):
    return [item and ast.dump(item) for item in parts(node)
            if item is None or not (isinstance(item, ast.Constant) if isinstance(node, ast.JoinedStr) else literal(item))]


def differences(old, new):
    if type(old) is not type(new):
        return None
    if isinstance(old, ast.Constant):
        return [] if ast.dump(old) == ast.dump(new) else [(old, new)]
    if isinstance(old, (*SEQUENCES, ast.Dict, ast.JoinedStr)):
        if len(parts(old)) != len(parts(new)) or isinstance(old, ast.JoinedStr):
            if ast.dump(old) == ast.dump(new):
                return []
            return [(old, new)] if fixed_parts(old) == fixed_parts(new) else None
    found = []
    for field in old._fields:
        left, right = getattr(old, field, None), getattr(new, field, None)
        if isinstance(left, list) and left and isinstance(left[0], ast.stmt):
            found.extend(paired(left, right))
            continue
        pairs = [(left, right)]
        if isinstance(left, list):
            if len(left) != len(right):
                return None
            pairs = zip(left, right)
        for one, two in pairs:
            if isinstance(one, ast.AST):
                inner = differences(one, two)
                if inner is None:
                    return None
                found.extend(inner)
            elif one != two:
                return None
    return found


def paired(old, new):
    found = []
    left, right = [ast.dump(node) for node in old], [ast.dump(node) for node in new]
    for tag, start, end, first, last in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for node in old[start:end]:
            for index in range(first, last):
                inner = differences(node, new[index])
                if inner is not None:
                    found.extend(inner)
                    first = index + 1
                    break
    return found


def root(node):
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


class Flow:
    def __init__(self, tree):
        self.nodes = list(ast.walk(tree))
        self.tree = tree
        self.parent = {child: node for node in self.nodes for child in ast.iter_child_nodes(node)}
        self.functions, self.modules, self.mock_calls = {}, {}, set()
        for node in self.nodes:
            if isinstance(node, FUNCTIONS):
                self.functions.setdefault(node.name, []).append(node)
            elif isinstance(node, ast.Import):
                for item in node.names:
                    self.modules[item.asname or item.name.split(".")[0]] = item.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom):
                for item in node.names:
                    self.modules[item.asname or item.name] = (node.module or "").split(".")[0]
                    if (node.module, item.name) == ("unittest.mock", "call"):
                        self.mock_calls.add(item.asname or item.name)
        self.classes = {node.name for node in self.nodes if isinstance(node, ast.ClassDef)}
        self.seen = set()
        self.sinks = None

    def chain(self, node):
        while node in self.parent:
            node = self.parent[node]
            yield node

    def scope(self, node):
        return next((item for item in self.chain(node) if isinstance(item, (*FUNCTIONS, ast.ClassDef))), self.tree)

    def owner(self, node):
        outer = [item for item in self.chain(node) if isinstance(item, FUNCTIONS)]
        return outer[-1] if outer else None

    def case(self, node):
        owner = self.owner(node)
        return owner.name if owner is not None and owner.name.startswith("test") else None

    def reaches(self, node, path=()):
        self.seen = set()
        kinds = set(self.climb(node, path))
        return kinds, sorted({name for name in (self.case(item) for item, _ in self.seen) if name})

    def climb(self, node, path):
        if (node, path) in self.seen:
            return
        self.seen.add((node, path))
        up = self.parent[node]
        keyword = None
        if isinstance(up, ast.keyword):
            keyword, up = up.arg, self.parent[up]
        loose = () if path == () else None
        if isinstance(up, ast.Call):
            yield from self.passed(up, node, keyword, path)
        elif isinstance(up, ast.Assert):
            yield "expected"
        elif isinstance(up, SEQUENCES):
            starred = any(isinstance(item, ast.Starred) for item in up.elts)
            yield from self.climb(up, None if path is None or starred else (up.elts.index(node), *path))
        elif isinstance(up, ast.Dict):
            yield from self.climb(up, None if path is None else (self.entry(up, node), *path))
        elif isinstance(up, ast.Attribute):
            call = self.parent[up]
            if isinstance(call, ast.Call) and call.func is up:
                if self.built(node):
                    yield from self.unresolved(call, node)
                    return
                if self.sinks is not None and up.attr not in PLAIN_METHODS:
                    self.sinks.append((call, node))
                yield from self.climb(call, self.method_path(up.attr, path))
            else:
                yield from self.climb(up, None)
        elif isinstance(up, ast.Subscript) and node is up.value:
            yield from self.indexed(up, path)
        elif isinstance(up, ast.IfExp) and node_within(node, up.test) and self.selects(up):
            yield "input"
        elif isinstance(up, ast.comprehension):
            if node is up.iter:
                yield from self.iterated(up.target, path)
            else:
                yield "unknown"
        elif isinstance(up, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            yield from self.climb(up, None if path is None else (ANY, *path))
        elif isinstance(up, (ast.For, ast.AsyncFor)):
            yield from self.iterated(up.target, path)
        elif isinstance(up, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            for target in up.targets if isinstance(up, ast.Assign) else [up.target]:
                yield from self.bound(target, None if isinstance(up, ast.AugAssign) else path)
            if isinstance(up, ast.NamedExpr):
                yield from self.climb(up, path)
        elif isinstance(up, ast.Return):
            for call in self.calls(self.scope(up)):
                yield from self.climb(call, path)
        elif isinstance(up, ast.Expr):
            return
        elif isinstance(up, (*FUNCTIONS, ast.ClassDef)) and node in up.decorator_list:
            yield "skip"
        elif isinstance(up, ast.expr):
            if self.sinks is not None and isinstance(up, ast.Compare):
                self.sinks.append((up, node))
            yield from self.climb(up, loose)
        else:
            yield "unknown"

    def entry(self, parent, node):
        if node in parent.keys:
            return KEY
        key = parent.keys[parent.values.index(node)]
        return ("value", key.value if isinstance(key, ast.Constant) else ANY)

    def method_path(self, name, path):
        if path == () or not path:
            return path
        first, *rest = path
        if name in ("items", "keys", "values"):
            value = isinstance(first, tuple)
            if name == "items":
                return (ANY, int(value), *rest)
            return (ANY, *rest) if value is (name == "values") else None
        return None

    def indexed(self, up, path):
        if not path or isinstance(up.slice, ast.Slice):
            yield from self.climb(up, path if path == () else None)
            return
        first, *rest = path
        if isinstance(up.slice, ast.Constant) and first is not ANY:
            if first is KEY or (first[1] if isinstance(first, tuple) else first) not in (up.slice.value, ANY):
                return
        yield from self.climb(up, tuple(rest))

    def selects(self, node):
        scope = self.owner(node)
        names = {item.id for item in ast.walk(node.test) if isinstance(item, ast.Name)}
        return scope is not None and not scope.name.startswith("test") and len(names) == 1

    def iterated(self, target, path):
        if path == ():
            yield "cases"
        elif path and isinstance(path[0], tuple):
            return
        else:
            yield from self.bound(target, path and path[1:])

    def bound(self, target, path):
        if isinstance(target, ast.Name):
            scope = self.scope(target)
            if isinstance(scope, ast.ClassDef):
                yield from self.attributes(target.id, path)
            yield from self.uses(target.id, scope, path)
        elif isinstance(target, (ast.Tuple, ast.List)):
            exact = path and isinstance(path[0], int) and not any(isinstance(x, ast.Starred) for x in target.elts)
            if exact and path[0] < len(target.elts):
                yield from self.bound(target.elts[path[0]], path[1:])
            else:
                for item in target.elts:
                    yield from self.bound(item, None)
        elif isinstance(target, ast.Starred):
            yield from self.bound(target.value, None)
        elif isinstance(target, ast.Subscript):
            yield from self.stored(target.value)
        elif isinstance(target, ast.Attribute) and root(target) in ("self", "cls", *self.classes):
            yield from self.attributes(target.attr, path)
        else:
            yield "unknown"

    def stored(self, base):
        if isinstance(base, ast.Name) and base.id not in self.modules:
            yield from self.uses(base.id, self.scope(base), None)
        elif isinstance(base, ast.Attribute) and root(base) in ("self", "cls"):
            yield from self.attributes(base.attr, None)
        else:
            yield "unknown"

    def uses(self, name, scope, path):
        for node in ast.walk(scope):
            if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load):
                inner = [item for item in self.chain(node) if isinstance(item, FUNCTIONS)]
                if isinstance(scope, FUNCTIONS):
                    inner = inner[:inner.index(scope)]
                if not any(self.local(name, item) for item in inner):
                    yield from self.climb(node, path)

    def local(self, name, function):
        return any(isinstance(node, ast.arg) and node.arg == name
                   or isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store)
                   for node in ast.walk(function))

    def attributes(self, name, path):
        for node in self.nodes:
            if (isinstance(node, ast.Attribute) and node.attr == name and isinstance(node.ctx, ast.Load)
                    and isinstance(node.value, ast.Name)):
                yield from self.climb(node, path)

    def calls(self, function):
        for node in self.nodes:
            if isinstance(node, ast.Call) and function in self.targets(node.func):
                yield node

    def sources(self, name, node):
        scope = self.owner(node) or self.tree
        for item in ast.walk(scope):
            if isinstance(item, ast.Assign):
                targets, value = item.targets, item.value
            elif isinstance(item, (ast.For, ast.AsyncFor, ast.comprehension)):
                targets, value = [item.target], item.iter
            else:
                continue
            if any(isinstance(x, ast.Name) and x.id == name for target in targets for x in ast.walk(target)):
                yield value

    def targets(self, func):
        if isinstance(func, ast.Attribute):
            return self.functions.get(func.attr, []) if root(func.value) in ("self", "cls", *self.classes) else []
        if not isinstance(func, ast.Name):
            return []
        if func.id in self.functions:
            return self.functions[func.id]
        return [item for value in self.sources(func.id, func) for node in ast.walk(value)
                if isinstance(node, (ast.Name, ast.Attribute))
                for item in self.functions.get(getattr(node, "attr", getattr(node, "id", None)), [])]

    def plain(self, name, node):
        values = list(self.sources(name, node))
        return bool(values) and all(
            not isinstance(item, ast.Call) or self.transparent(item) for value in values for item in ast.walk(value))

    def transparent(self, call):
        name = root(call.func)
        if name is None:
            return True
        if name in self.modules:
            module = self.modules[name]
            if name in self.mock_calls or module == "unittest" and any(
                    isinstance(item, ast.Attribute) and item.attr == "call" for item in ast.walk(call.func)):
                return True
            return module in sys.stdlib_module_names and module not in RUNNERS
        return isinstance(call.func, ast.Name) and hasattr(builtins, name)

    def origins(self, node):
        if isinstance(node, ast.Name):
            scope = self.owner(node) or self.tree
            for item in ast.walk(scope):
                if isinstance(item, (ast.AnnAssign, ast.NamedExpr)) and getattr(item.target, "id", None) == node.id:
                    yield item.value
                elif isinstance(item, ast.withitem) and getattr(item.optional_vars, "id", None) == node.id:
                    yield item.context_expr
            yield from self.sources(node.id, node)
            if scope is not self.tree:
                yield from (item.value for item in self.tree.body if isinstance(item, ast.Assign)
                            and any(getattr(target, "id", None) == node.id for target in item.targets))
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
            yield from (item.value for item in self.nodes if isinstance(item, ast.Assign)
                        and any(getattr(target, "attr", getattr(target, "id", None)) == node.attr
                                for target in item.targets))

    def produced(self, node, seen):
        for item in ast.walk(node):
            if item in seen:
                continue
            seen.add(item)
            if isinstance(item, ast.Call) and not self.transparent(item) and not self.builds(item):
                func = item.func
                if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                        and self.plain(func.value.id, func)):
                    return True
            if any(value is not None and self.produced(value, seen) for value in self.origins(item)):
                return True
        return False

    def builds(self, node):
        if not isinstance(node, ast.Call) or not isinstance(node.func, (ast.Name, ast.Attribute)):
            return False
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        return (name[:1].isupper() and self.modules.get(root(node.func), "") not in sys.stdlib_module_names
                and root(node.func) in self.modules)

    def built(self, node):
        return self.builds(node) or any(self.builds(value) for value in self.origins(node))

    def operands(self, sink):
        if isinstance(sink, ast.Compare):
            return [sink.left, *sink.comparators]
        receiver = [sink.func.value] if isinstance(sink.func, ast.Attribute) else []
        return [*receiver, *sink.args, *(item.value for item in sink.keywords)]

    def mixed(self, sink, node, known):
        return any(self.produced(item, set(known)) for item in self.operands(sink) if not node_within(node, item))

    def raising(self, call):
        return any(isinstance(item.context_expr, ast.Call) and getattr(item.context_expr.func, "attr", "") in RAISES
                   for block in self.chain(call) if isinstance(block, (ast.With, ast.AsyncWith))
                   and not any(node_within(call, item) for item in block.items) for item in block.items)

    def checked(self, call):
        outer, self.seen, self.sinks = self.seen, set(), []
        try:
            kinds = set(self.climb(call, None))
            sinks, visited = self.sinks, {node for node, _ in self.seen}
        finally:
            self.seen, self.sinks = outer, None
        known = {item for node in visited if node is call or isinstance(node, ast.Call) and self.targets(node.func)
                 for item in ast.walk(node)}
        return ((bool(sinks) or "expected" in kinds or self.raising(call))
                and not any(self.mixed(sink, node, known) for sink, node in sinks))

    def unresolved(self, call, node):
        if self.sinks is not None:
            self.sinks.append((call, node))
        elif self.mixed(call, node, ()) or not self.checked(call):
            yield "unknown"
        else:
            yield "input"

    def passed(self, call, node, keyword, path):
        func = call.func
        name = getattr(func, "attr", getattr(func, "id", ""))
        index = call.args.index(node) if node in call.args else None
        if node is func:
            if self.sinks is not None:
                self.sinks.append((call, node))
            yield from self.climb(call, None)
        elif name in RAISES and index is not None and index >= RAISES[name]:
            yield "input"
        elif name.startswith("assert") or name == "fail":
            if self.sinks is not None:
                self.sinks.append((call, node))
            yield "expected"
        elif name == "subTest":
            return
        elif name.lower().startswith("skip"):
            yield "skip"
        elif self.targets(func):
            for function in self.targets(func):
                yield from self.parameter(function, func, index, keyword, path)
        elif self.transparent(call):
            if isinstance(self.parent[call], ast.Expr):
                yield "input"
            yield from self.climb(call, self.argument_path(name, index, keyword, path))
        elif JUDGES.match(name) or self.modules.get(root(func), "").startswith("test") or name in self.classes:
            if self.sinks is not None:
                self.sinks.append((call, node))
            yield "unknown"
        elif self.builds(call):
            yield from self.climb(call, None)
        elif root(func) in self.modules:
            yield from self.unresolved(call, node)
        elif not isinstance(func, (ast.Attribute, ast.Subscript)) or isinstance(func.value, ast.Name) and func.value.id in ("self", "cls"):
            if self.sinks is not None:
                self.sinks.append((call, node))
            yield "unknown"
        elif isinstance(func.value, ast.Name) and self.plain(func.value.id, func):
            if name in MUTATORS:
                yield from self.uses(func.value.id, self.scope(func), None)
            yield from self.climb(call, None)
        else:
            yield from self.unresolved(call, node)

    def argument_path(self, name, index, keyword, path):
        if name == "dict" and keyword:
            return None if path is None else (("value", keyword), *path)
        if path == () or path is None:
            return path
        if name in ("list", "tuple", "sorted", "reversed"):
            return (ANY, *path[1:])
        if name == "enumerate":
            return (ANY, 1, *path[1:])
        if name == "zip" and index is not None:
            return (ANY, index, *path[1:])
        return None

    def parameter(self, function, func, index, keyword, path):
        names = [item.arg for item in (*function.args.posonlyargs, *function.args.args)]
        if names and names[0] in ("self", "cls"):
            names = names[1:]
        allowed = {*names, *(item.arg for item in function.args.kwonlyargs)}
        name = keyword if index is None else names[index] if index < len(names) else None
        if name not in allowed:
            yield "unknown"
            return
        yield from self.uses(name, function, path)


def node_within(node, block):
    return any(node is item for item in ast.walk(block))


REASONS = (("expected", "assertions", "預期值改變"), ("skip", "skip", "略過條件改變"),
           ("cases", "test_count", "案例資料筆數改變"), ("unknown", "assertions", "無法確認改變的值只是輸入"))


def assigned(method):
    values = {}
    for node in ast.walk(method):
        if isinstance(node, ast.Assign):
            values.setdefault(tuple(map(ast.dump, node.targets)), []).append(node.value)
    return values


def methods(tree):
    return {(cls.name, node.name): node for cls in tree.body if isinstance(cls, ast.ClassDef)
            for node in cls.body if isinstance(node, FUNCTIONS) and node.name.startswith("test")}


def short(node):
    text = " ".join(ast.unparse(node).split())
    return text if len(text) <= 80 else text[:77] + "..."


def compare(before, after):
    old, new = ast.parse(before), ast.parse(after)
    flow = Flow(old)
    inputs, problems, reverted = [], [], False
    for left, right in paired(old.body, new.body):
        owner = flow.owner(left)
        if owner is not None and not owner.name.startswith("test"):
            continue
        kinds, cases = flow.reaches(left)
        if kinds == {"input"}:
            inputs.append(dict(case="、".join(cases), before=short(left), after=short(right)))
            for field in right._fields:
                setattr(right, field, getattr(left, field, None))
            reverted = True
            continue
        for kind, key, reason in REASONS:
            if kind in kinds:
                problems.append((key, "、".join(cases), f"{reason}（{short(left)} → {short(right)}）"))
                break
    current = methods(new)
    for key, method in methods(old).items():
        if key not in current or any(case == key[1] for _, case, _ in problems):
            continue
        values = assigned(current[key])
        for target, original in assigned(method).items():
            if list(map(ast.dump, original)) == list(map(ast.dump, values.get(target, []))):
                continue
            if any(literal(value) and "expected" in flow.reaches(value)[0] for value in original):
                problems.append(("assertions", key[1], f"預期值改變（{short(original[0])}）"))
                break
    return ast.unparse(new).encode() if reverted else after, inputs, problems
