#!/usr/bin/env python3
"""init 框架（#250）：項目註冊表、dry-run 預設、同意才寫、冪等、<ws>/.herdr-tracks/init.json 標記。

骨架：介面已定，行為尚未實作（由後續 commit 以先紅後綠補上）。
"""
import dataclasses
import os
import re
import sys
from typing import Callable, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
STATES = ("done", "missing", "conflict")


class InitError(Exception):
    pass


class ConsentRequired(InitError):
    pass


class UnsafeLocation(InitError):
    pass


@dataclasses.dataclass
class Status:
    state: str
    detail: str = ""
    diff: str = ""


@dataclasses.dataclass
class Item:
    name: str
    version: int
    check: Callable
    question: str
    apply: Callable
    writes_repo: bool = False


REGISTRY = []
NAME_RX = re.compile(r"^[a-z][a-z0-9_-]*$")


@dataclasses.dataclass
class Context:
    """傳給項目的 check／apply 的環境：ws、HOME、選項。"""
    ws: str
    home: str
    consent: Optional[bool] = None
    options: dict = dataclasses.field(default_factory=dict)


def register(item, registry=None):
    """把一個項目掛入註冊表（預設是全域 REGISTRY；測試可傳自己的清單）。名稱重複或欄位不全一律拒絕。"""
    reg = REGISTRY if registry is None else registry
    if not isinstance(item.name, str) or not NAME_RX.match(item.name):
        raise InitError(f"項目名稱需為小寫英數、-、_ 且以字母開頭：{item.name!r}")
    if not isinstance(item.version, int) or isinstance(item.version, bool) or item.version < 1:
        raise InitError(f"項目 {item.name} 的版本號需為 >= 1 的整數")
    if not callable(item.check) or not callable(item.apply):
        raise InitError(f"項目 {item.name} 需要可呼叫的 check 與 apply")
    if not isinstance(item.question, str) or not item.question.strip():
        raise InitError(f"項目 {item.name} 需要引導問題（question）")
    if any(i.name == item.name for i in reg):
        raise InitError(f"項目 {item.name} 已註冊，不重複掛入")
    reg.append(item)
    return item


def items(registry=None):
    return list(REGISTRY if registry is None else registry)


def skill_version():
    raise NotImplementedError


def compare_versions(a, b):
    raise NotImplementedError


def ensure_outside_git(path):
    raise NotImplementedError


def marker_path(ws):
    return os.path.join(ws, ".herdr-tracks", "init.json")


def load_marker(ws):
    raise NotImplementedError


def evaluate(item, ctx):
    """執行項目的 check；例外或不認得的狀態一律當作 conflict，絕不當作 done。"""
    try:
        st = item.check(ctx)
        if not isinstance(st, Status) or st.state not in STATES:
            raise ValueError(f"check 回傳了不認得的狀態：{getattr(st, 'state', st)!r}")
    except Exception as e:  # noqa: BLE001  項目的 check 由各 issue 實作，任何失敗都要被擋成非 done
        return Status("conflict", f"檢查失敗：{e}")
    return st


ACTION = {"done": "skip", "missing": "write", "conflict": "manual"}


def _row(item, st):
    return {"name": item.name, "version": item.version, "state": st.state, "detail": st.detail, "diff": st.diff,
            "question": item.question, "action": ACTION[st.state]}


def run(ws, dry_run=True, consent=None, registry=None, home=None, options=None, only=None):
    ws = os.path.abspath(ws)
    if not os.path.isdir(ws):
        raise InitError(f"ws 不存在：{ws}（init 不建立 ws 本身）")
    chosen = items(registry)
    if only is not None:
        unknown = [n for n in only if n not in {i.name for i in chosen}]
        if unknown:
            raise InitError("找不到項目：" + "、".join(unknown))
        chosen = [i for i in chosen if i.name in only]
    ctx = Context(ws, home or os.path.expanduser("~"), consent, dict(options or {}))
    rows = [_row(i, evaluate(i, ctx)) for i in chosen]
    plan = {"applied": False, "ws": ws, "items": rows}
    if dry_run:
        return plan
    raise NotImplementedError


def main(argv=None):
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
