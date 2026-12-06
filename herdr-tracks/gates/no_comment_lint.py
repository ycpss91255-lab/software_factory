#!/usr/bin/env python3
import ast
import io
import os
import re
import tokenize

ENV_TOKEN = r"(?:linux|macos|windows|wsl|posix|docker|ci|python>=\d+(?:\.\d+)*|bash>=\d+(?:\.\d+)*)"
ENV_MARKER = r"env:\s*" + ENV_TOKEN + r"(?:\s*,\s*" + ENV_TOKEN + r")*"
PY_MARKERS = tuple(re.compile(p) for p in (
    r"noqa(?::\s*[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*)?",
    r"type:\s*ignore(?:\[[\w-]+(?:\s*,\s*[\w-]+)*\])?",
    r"pragma:\s*no (?:cover|branch)",
    r"fmt:\s*(?:off|on|skip)",
    r"pylint:\s*disable=[\w-]+(?:,[\w-]+)*",
    ENV_MARKER,
))
ENCODING = re.compile(r"#\s*(?:-\*-\s*coding:\s*[\w.-]+\s*-\*-|vim:\s*set\s+fileencoding=[\w.-]+\s*:|coding[:=]\s*[\w.-]+)")
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
PY_EXT = (".py",)
STRING_NODES = tuple(getattr(ast, n) for n in ("JoinedStr", "TemplateStr") if hasattr(ast, n))


def _violation(path, line, kind, text):
    return {"path": path, "line": line, "kind": kind, "text": text.strip()}


def allowed(comment, line, markers, encoding=False):
    if line == 1 and comment.startswith("#!"):
        return True
    if encoding and line in (1, 2) and ENCODING.fullmatch(comment.strip()):
        return True
    parts = [p.strip() for p in comment.split("#")[1:]]
    return bool(parts) and all(any(m.fullmatch(p) for m in markers) for p in parts)


def added_lines(diff):
    out, path, new, old_left, new_left = {}, None, 0, 0, 0
    for raw in (diff or "").splitlines():
        if old_left > 0 or new_left > 0:
            tag = raw[:1]
            if tag == "\\":
                continue
            if tag == "-":
                old_left -= 1
            elif tag == "+":
                if path:
                    out.setdefault(path, set()).add(new)
                new, new_left = new + 1, new_left - 1
            else:
                new, old_left, new_left = new + 1, old_left - 1, new_left - 1
            continue
        m = HUNK.match(raw)
        if m:
            old_left = int(m.group(1)) if m.group(1) is not None else 1
            new = int(m.group(2))
            new_left = int(m.group(3)) if m.group(3) is not None else 1
        elif raw.startswith("diff --git "):
            path = None
        elif raw.startswith("+++ "):
            p = raw[4:].strip()
            path = None if p == "/dev/null" else (p[2:] if p.startswith("b/") else p)
    return out


def check_python(path, text, lines):
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        return [_violation(path, e.lineno or 1, "unparsable", e.msg or "")]
    src = text.splitlines()
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Expr):
            continue
        v = node.value
        if not (isinstance(v, STRING_NODES) or (isinstance(v, ast.Constant) and isinstance(v.value, (str, bytes)))):
            continue
        if set(range(node.lineno, (node.end_lineno or node.lineno) + 1)) & lines:
            out.append(_violation(path, node.lineno, "docstring", src[node.lineno - 1]))
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type == tokenize.COMMENT and tok.start[0] in lines and not allowed(tok.string, tok.start[0], PY_MARKERS, True):
            out.append(_violation(path, tok.start[0], "comment", tok.string))
    return out


def language(path, text=None):
    if path.endswith(PY_EXT):
        return "python"
    first = (text or "").split("\n", 1)[0]
    if first.startswith("#!") and "python" in first:
        return "python"
    return None


def needs_source(path):
    return language(path) is not None or "." not in os.path.basename(path)


def check_diff(diff, read):
    out = []
    for path, lines in sorted(added_lines(diff).items()):
        known = language(path)
        if not needs_source(path):
            continue
        text = read(path)
        if text is None:
            if known:
                out.append(_violation(path, 0, "unreadable", "取不到檔案內容"))
            continue
        if language(path, text) == "python":
            out += check_python(path, text, lines)
    return sorted(out, key=lambda v: (v["path"], v["line"], v["kind"]))
