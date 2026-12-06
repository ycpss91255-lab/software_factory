"""init 測試共用夾具：臨時 ws、假項目、整個目錄樹的快照。"""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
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


def complete_marker(ws, skill_version=None, drop=(), states=None, versions=None):
    """在 ws 寫一份「所有已註冊項目都完成」的 init.json（直接寫檔，不經 init.run，不碰信任設定）。
    由註冊表現況產生，之後新增項目不用改；drop 略過某些項目、states／versions 覆寫個別項目，用來造缺項、未完成、版本落後。"""
    import json
    os.makedirs(os.path.join(ws, ".herdr-tracks"), exist_ok=True)
    rows = {}
    for it in init.items():
        if it.name in drop:
            continue
        st = (states or {}).get(it.name, "done")
        rows[it.name] = {"version": (versions or {}).get(it.name, it.version), "state": st,
                         "completed_at": "2026-01-01T00:00:00+00:00" if st == "done" else None}
    body = {"schema": init.SCHEMA, "skill_version": skill_version or init.skill_version(), "items": rows,
            "updated_at": "2026-01-01T00:00:00+00:00"}
    with open(init.marker_path(ws), "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, indent=2)
    return init.marker_path(ws)


CHAIN_ACCOUNTS = {"lead": "lead-acct", "builder": "bld", "test_writer": "tw", "acceptance": "acc", "final_reviewer": "fin"}
CHAIN_CFG = {"forge": {"accounts": dict(CHAIN_ACCOUNTS)}}
CHAIN_TOML = "[forge.accounts]\n" + "".join(f'{k} = "{v}"\n' for k, v in CHAIN_ACCOUNTS.items())
FAKE_GH = '#!/bin/sh\nif [ "$1 $2" = "auth token" ]; then echo fake-token; exit 0; fi\nexit 1\n'


def fake_gh_env(root, script=FAKE_GH):
    d = os.path.join(root, "fake-gh-bin")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "gh")
    with open(p, "w", encoding="utf-8") as f:
        f.write(script)
    os.chmod(p, 0o755)
    return dict(os.environ, PATH=d + os.pathsep + os.environ.get("PATH", ""))


def fake_gh_login():
    import use_check
    from unittest import mock
    p = mock.patch.object(use_check, "gh_logged_in", lambda acct, host: True)
    p.start()
    unittest.addModuleCleanup(p.stop)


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
