"""worktree 佈局共用規則（#238，對齊 agent_harness 的 Repo location and worktrees）。

新結構：<ws>/worktree/<issue>/<slug>/，兩層固定（slug 這層即使一個 issue 只有一棵也要有）。
  - 第一層是 issue 編號（沒有 issue 的工作用用途名，例如 adr-0010）；第二層 slug 取分支描述的部分：
    分支 fix/1073-review → worktree/1073/review；沒有描述（fix/42）→ worktree/42/fix；描述中的 / 轉為 -。
  - 舊結構 <ws>/.worktree/<分支，/ 換成 ->/ 在過渡期仍可定位與清理；新建一律用新位置。
推導規則與 worktree-add.sh 完全一致（tests/test_wtlayout.py 有對照測試）。
"""
import os
import re

NEW_DIR = "worktree"
LEGACY_DIR = ".worktree"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_BRANCH = re.compile(r"^([^/]+)/([0-9]+)(?:-(.+))?$")


def _clean(text):
    return re.sub(r"[^A-Za-z0-9._-]", "-", text.replace("/", "-"))


def parse_branch(branch):
    """分支 <type>/<編號>[-<描述>] → (issue, slug)；不符合慣例回傳 None。"""
    m = _BRANCH.match(branch or "")
    if not m:
        return None
    return m.group(2), _clean(m.group(3) or m.group(1))


def new_path(ws, branch, issue=None):
    """新結構的路徑。分支不含編號時用 issue 參數當第一層（slug 取分支最後一段）；兩者都沒有就是 ValueError。"""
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
    """該分支的 worktree 實際位置：新位置存在就用新的；否則舊位置存在就用舊的；都沒有就回傳新位置（新建一律用新位置）。"""
    try:
        new = new_path(ws, branch, issue)
    except ValueError:
        return legacy_path(ws, branch)
    if isdir(new):
        return new
    old = legacy_path(ws, branch)
    return old if isdir(old) else new


def is_conforming(ws, path):
    """path 是否為 <ws>/worktree/<issue>/<slug>（絕對路徑、恰好兩層、名稱合法、不含 ..）。"""
    root = ws.rstrip("/") + "/" + NEW_DIR + "/"
    if not path.startswith(root):
        return False
    parts = path[len(root):].split("/")
    return len(parts) == 2 and all(NAME_RE.match(x) and x != ".." and ".." not in x for x in parts)
