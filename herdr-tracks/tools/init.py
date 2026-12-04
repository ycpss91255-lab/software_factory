#!/usr/bin/env python3
"""init 框架（#250）：項目註冊表、dry-run 預設、同意才寫、冪等、<ws>/.herdr-tracks/init.json 標記。

骨架：介面已定，行為尚未實作（由後續 commit 以先紅後綠補上）。
"""
import dataclasses
import os
import re
import subprocess
import sys
import tempfile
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


CONSENT_HELP = ("init：未取得使用者同意，拒絕寫入任何東西。原因：寫入必須由使用者明確同意（預設只 dry-run）。"
                "修正範例：先看 dry-run 計畫，確認後執行 python3 herdr-tracks/tools/init.py --ws <ws> --apply --yes")


def require_consent(consent):
    """唯一的同意判定：只有布林 True 算同意。None、False、空字串、"y"、1 等一律拒絕。"""
    if consent is not True:
        raise ConsentRequired(CONSENT_HELP)


def _atomic_write(path, text):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".init-")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def _write_text(self, path, text, overwrite=False):
    """項目寫入 ws 下的檔案的唯一入口：先驗同意；預設不覆蓋已存在的檔。"""
    require_consent(self.consent)
    root = os.path.realpath(self.ws)
    real = os.path.realpath(path)
    if real != root and not real.startswith(root.rstrip(os.sep) + os.sep):
        raise InitError(f"拒絕寫入 {path}：不在 ws（{self.ws}）之下。skill 的設定與狀態只放 <ws>")
    ensure_outside_git(path)
    if os.path.exists(path) and not overwrite:
        raise InitError(f"{path} 已存在，不覆蓋（冪等：只補缺少的）")
    _atomic_write(path, text)
    return path


Context.write_text = _write_text


def apply_item(item, ctx):
    """執行項目的寫入動作的唯一入口：先驗同意，再呼叫 item.apply。"""
    require_consent(ctx.consent)
    return item.apply(ctx)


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


def _git_dir_of(path):
    """path 最近的既有祖先若在 git repo（工作樹或 .git 內）就回傳 repo 的 git 目錄，否則 None；無法判定時丟 UnsafeLocation。"""
    probe = os.path.realpath(path)
    while not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in ("GIT_CONFIG_NOSYSTEM",)}
    try:
        p = subprocess.run(["git", "-C", probe, "rev-parse", "--absolute-git-dir"], capture_output=True, text=True, env=env)
    except OSError as e:
        raise UnsafeLocation(f"無法確認 {path} 不在 git 工作樹內（git 無法執行：{e}），為安全起見拒絕寫入") from e
    return p.stdout.strip() or "(git)" if p.returncode == 0 else None


def ensure_outside_git(path):
    """硬規則的強制點：skill 的設定、政策檔、hook 腳本與狀態不得進 repo 歷史，目標在任何 git 工作樹內就拒絕。"""
    gd = _git_dir_of(path)
    if gd is not None:
        raise UnsafeLocation(
            f"拒絕寫入 {path}：它位於 git 工作樹內（{gd}）。原因：skill 的設定、政策檔、hook 腳本與狀態一律放 <ws> 下，不進 repo 歷史。"
            "修正範例：把 --ws 指到不在任何 git repo 內的資料夾，例如 python3 herdr-tracks/tools/init.py --ws ~/work/demo_ws")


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
    if not dry_run:
        require_consent(consent)   # 沒同意就在做任何事之前拒絕
    ensure_outside_git(ws)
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
    require_consent(consent)
    plan["applied"], plan["failed"] = True, False
    for item, row in zip(chosen, rows):
        if row["state"] != "missing":
            continue
        try:
            apply_item(item, ctx)
            row["action"] = "applied"
        except ConsentRequired:
            raise
        except Exception as e:  # noqa: BLE001  一個項目失敗不影響其他項目，但要回報
            row["action"], row["detail"], plan["failed"] = "failed", f"寫入失敗：{e}", True
        st = evaluate(item, ctx)
        row["state"], row["diff"] = st.state, st.diff
        if row["action"] == "applied":
            row["detail"] = st.detail
    return plan


def main(argv=None):
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
