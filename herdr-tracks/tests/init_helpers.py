"""init 測試共用夾具：臨時 ws、假項目、整個目錄樹的快照。"""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import init  # noqa: E402


def snapshot(root):
    """目錄樹快照（相對路徑 -> 內容雜湊或 dir）；用來證明「沒有寫入任何東西」與「第二次無變更」。"""
    snap = {}
    for base, dirs, files in os.walk(root):
        for d in dirs:
            snap[os.path.relpath(os.path.join(base, d), root)] = "dir"
        for f in files:
            p = os.path.join(base, f)
            with open(p, "rb") as fh:
                snap[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()
    return snap


class FakeItem:
    """可設定狀態的假項目：done 之後 apply 會把 ws 下的檔案寫出來，check 看檔案是否存在。"""

    def __init__(self, name, filename=None, version=1, conflict=False):
        self.name, self.filename, self.version, self.conflict = name, filename or name + ".txt", version, conflict
        self.applied = 0

    def check(self, ctx):
        p = os.path.join(ctx.ws, ".herdr-tracks", self.filename)
        if self.conflict:
            return init.Status("conflict", "已存在但內容不同", diff="- a\n+ b")
        return init.Status("done" if os.path.exists(p) else "missing", self.filename)

    def apply(self, ctx):
        self.applied += 1
        ctx.write_text(os.path.join(ctx.ws, ".herdr-tracks", self.filename), self.name)

    def item(self):
        return init.Item(self.name, self.version, self.check, f"要建立 {self.filename} 嗎？", self.apply)


class WsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "demo_ws")
        os.makedirs(self.ws)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
