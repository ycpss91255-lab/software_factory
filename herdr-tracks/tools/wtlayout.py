"""worktree 佈局共用規則（#238）：<ws>/worktree/<issue>/<slug>。（紅 commit 的樁，實作見綠 commit）"""


def parse_branch(branch):
    raise NotImplementedError


def new_path(ws, branch, issue=None):
    raise NotImplementedError


def legacy_path(ws, branch):
    raise NotImplementedError


def locate(ws, branch, issue=None, isdir=None):
    raise NotImplementedError


def is_conforming(ws, path):
    raise NotImplementedError
