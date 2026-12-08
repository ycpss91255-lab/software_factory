import ast
import posixpath
import re

HOME_PATH = re.compile(r"~/\.(?:claude|codex|gemini)\b|/home/[\w.-]+")
EXPAND_HOME = re.compile(r"""\bexpanduser\(\s*(['"])~\1\s*\)""")
SHELL_QUOTED = re.compile("'([^']*)'" '|"([^"]*)"')
PATH_TYPES ={"Path", "PurePath", "PosixPath", "PurePosixPath"}


def _name(func):
    return getattr(func, "attr", getattr(func, "id", None))


def _all(nodes):
    parts = [constant_text(node) for node in nodes]
    return None if None in parts else parts


def _format(template, args, keywords):
    if any(k.arg is None for k in keywords):
        return None
    values = _all(args)
    named = _all([k.value for k in keywords])
    if values is None or named is None:
        return None
    try:
        return template.format(*values, **dict(zip([k.arg for k in keywords], named)))
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None


def _percent(template, right):
    if isinstance(right, ast.Dict):
        keys, values = (None, None) if None in right.keys else (_all(right.keys), _all(right.values))
        if keys is None or values is None:
            return None
        args = dict(zip(keys, values))
    else:
        values = _all(right.elts) if isinstance(right, ast.Tuple) else _all([right])
        if values is None:
            return None
        args = tuple(values)
    try:
        return template % args
    except (KeyError, TypeError, ValueError):
        return None


def constant_text(node):
    match node:
        case ast.Constant(value=str() as value):
            return value
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            parts = _all([left, right])
            return None if parts is None else "".join(parts)
        case ast.BinOp(left=left, op=ast.Div(), right=right):
            parts = _all([left, right])
            return None if parts is None else posixpath.join(*parts)
        case ast.BinOp(left=left, op=ast.Mod(), right=right):
            template = constant_text(left)
            return None if template is None else _percent(template, right)
        case ast.JoinedStr(values=values):
            parts = _all(values)
            return None if parts is None else "".join(parts)
        case ast.FormattedValue(value=value, conversion=-1 | 115, format_spec=None):
            return constant_text(value)
        case ast.Call(func=ast.Attribute(value=template, attr="format"), args=args, keywords=keywords):
            text = constant_text(template)
            return None if text is None else _format(text, args, keywords)
        case ast.Call(func=ast.Attribute(value=receiver, attr="join"),
                      args=[ast.List(elts=elts) | ast.Tuple(elts=elts)], keywords=[]) if (sep := constant_text(receiver)) is not None:
            parts = _all(elts)
            return None if parts is None else sep.join(parts)
        case ast.Call(func=ast.Attribute(attr="join"), args=args, keywords=[]) if args:
            parts = _all(args)
            return None if parts is None else posixpath.join(*parts)
        case ast.Call(func=func, args=args, keywords=[]) if args and _name(func) in PATH_TYPES:
            parts = _all(args)
            return None if parts is None else posixpath.join(*parts)
        case _:
            return None


def matching_lines(source, suffix):
    numbers = {
        number for number, line in enumerate(source.splitlines(), 1)
        if HOME_PATH.search(line) or EXPAND_HOME.search(line)
        or (suffix != ".py" and HOME_PATH.search(SHELL_QUOTED.sub(lambda m: m.group(m.lastindex), line)))
    }
    if suffix == ".py":
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.Constant, ast.BinOp, ast.JoinedStr, ast.Call)):
                value = constant_text(node)
                if value is not None and HOME_PATH.search(value):
                    numbers.add(node.lineno)
            if isinstance(node, ast.Call) and _name(node.func) == "expanduser":
                given = node.args[:1] + [k.value for k in node.keywords if k.arg == "path"]
                if any(constant_text(arg) == "~" for arg in given):
                    numbers.add(node.lineno)
            match node:
                case ast.Call(func=ast.Attribute(value=receiver, attr="expanduser"), args=[]):
                    if constant_text(receiver) == "~":
                        numbers.add(node.lineno)
    return sorted(numbers)
