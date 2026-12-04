#!/usr/bin/env python3
"""init 與 use 共用的契約（#287）：標記格式、版本比較、必備項目表。只讀，不寫任何東西。

init（tdd-workflow-init）寫 <ws>/.herdr-tracks/init.json；use（tdd-workflow）的預檢只透過這個模組讀它。
版本只由 init 寫入標記，use 只讀並在不一致時停下；兩邊不能各寫一份格式或比較規則。
REQUIRED_ITEMS 是 init 註冊表的名稱與版本；init_items 註冊項目時版本取自這裡，測試確認兩者一致。
"""
import json
import os
import re
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
STATES = ("done", "missing", "conflict")
REQUIRED_ITEMS = {"trust": 1, "issue-pr-templates": 1, "issue-lint-since": 1, "sandbox-consent": 1}
Required = namedtuple("Required", "name version")


def items():
    """use 預檢要求 done 的項目（名稱與版本）。"""
    return [Required(n, v) for n, v in REQUIRED_ITEMS.items()]


VERSION_FILE = os.path.join(HERE, "..", "VERSION")
SCHEMA = 1


def skill_version():
    """skill 版本，取自 herdr-tracks/VERSION。"""
    with open(VERSION_FILE, encoding="utf-8") as f:
        return f.read().strip()


def _vkey(v):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v.strip()) if isinstance(v, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


def compare_versions(a, b):
    """-1、0、1；任一邊不是 X.Y.Z 就回傳 None（呼叫端自行決定怎麼處理）。"""
    ka, kb = _vkey(a), _vkey(b)
    if ka is None or kb is None:
        return None
    return (ka > kb) - (ka < kb)


def marker_path(ws):
    return os.path.join(ws, ".herdr-tracks", "init.json")


def _entry_problem(e):
    if not isinstance(e, dict):
        return "不是物件"
    v = e.get("version")
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        return "version 缺少或不是 >= 1 的整數"
    if e.get("state") not in STATES:
        return f"state 不是 {'、'.join(STATES)} 之一"
    c = e.get("completed_at")
    if e["state"] == "done" and not (isinstance(c, str) and c):
        return "done 的項目缺 completed_at"
    if e["state"] != "done" and c is not None:
        return "未完成的項目不該有 completed_at"
    return None


def load_marker(ws):
    """讀 init.json；回傳 {path, status: absent|ok|corrupt, reason, skill_version, items, problems}。
    損毀（無法解析、頂層缺欄位或型別錯）時 items 為空，絕不當作已完成；個別壞掉的項目記錄丟棄並列在 problems。"""
    path = marker_path(ws)
    out = {"path": path, "status": "absent", "reason": "", "skill_version": None, "items": {}, "problems": []}
    if not os.path.exists(path):
        return out

    def corrupt(why):
        out.update(status="corrupt", reason=why, skill_version=None, items={}, problems=[])
        return out
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:       # UnicodeDecodeError 與 JSONDecodeError 都是 ValueError
        return corrupt(f"無法讀取或解析：{e}")
    if not isinstance(d, dict):
        return corrupt("頂層不是物件")
    if d.get("schema") != SCHEMA:
        return corrupt(f"schema 不是 {SCHEMA}")
    if not isinstance(d.get("skill_version"), str) or not d["skill_version"]:
        return corrupt("缺少 skill_version")
    if not isinstance(d.get("items"), dict):
        return corrupt("缺少 items 或不是物件")
    out.update(status="ok", skill_version=d["skill_version"])
    for name, e in d["items"].items():
        why = _entry_problem(e)
        if why:
            out["problems"].append(f"{name}: {why}")
        else:
            out["items"][name] = {"version": e["version"], "state": e["state"], "completed_at": e["completed_at"]}
    return out
