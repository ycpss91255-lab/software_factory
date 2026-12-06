import os
import re

NEW_DIR = "worktree"
LEGACY_DIR = ".worktree"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_BRANCH = re.compile(r"^([^/]+)/([0-9]+)(?:-(.+))?$")


def _clean(text):
    return re.sub(r"[^A-Za-z0-9._-]", "-", text.replace("/", "-"))


def parse_branch(branch):
    m = _BRANCH.match(branch or "")
    if not m:
        return None
    return m.group(2), _clean(m.group(3) or m.group(1))


def new_path(ws, branch, issue=None):
    parsed = parse_branch(branch)
    if parsed:
        group, slug = (str(issue) if issue is not None else parsed[0]), parsed[1]
    elif issue is not None:
        group, slug = str(issue), _clean((branch or "").rsplit("/", 1)[-1])
    else:
        raise ValueError(f"分支 {branch!r} 不含 issue 編號（期望 <type>/<編號>-<描述>），無法推得 worktree/<issue>/<slug>")
    if not (NAME_RE.match(group) and NAME_RE.match(slug)) or ".." in group + slug:
        raise ValueError(f"issue {group!r} 或 slug {slug!r} 不合法（僅限英數與 . _ -）")
    return f"{ws.rstrip('/')}/{NEW_DIR}/{group}/{slug}"


def legacy_path(ws, branch):
    return f"{ws.rstrip('/')}/{LEGACY_DIR}/{branch.replace('/', '-')}"


def locate(ws, branch, issue=None, isdir=os.path.isdir):
    try:
        new = new_path(ws, branch, issue)
    except ValueError:
        return legacy_path(ws, branch)
    if isdir(new):
        return new
    old = legacy_path(ws, branch)
    return old if isdir(old) else new


def is_conforming(ws, path):
    root = ws.rstrip("/") + "/" + NEW_DIR + "/"
    if not path.startswith(root):
        return False
    parts = path[len(root):].split("/")
    return len(parts) == 2 and all(NAME_RE.match(x) and x != ".." and ".." not in x for x in parts)
