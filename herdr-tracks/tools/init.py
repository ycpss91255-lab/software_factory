#!/usr/bin/env python3
"""init 框架（#250）：項目註冊表、dry-run 預設、同意才寫、冪等、<ws>/.herdr-tracks/init.json 標記。

骨架：介面已定，行為尚未實作（由後續 commit 以先紅後綠補上）。
"""
import dataclasses
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from typing import Callable, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python3 -I 不含腳本目錄
    sys.path.insert(0, HERE)
if __name__ == "__main__":             # 當腳本執行時，讓 init_items 的 `import init` 拿到同一份模組與註冊表
    sys.modules.setdefault("init", sys.modules[__name__])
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


_builtin_loaded = []


def _ensure_builtin():
    """第一次用到全域註冊表時掛入內建項目（trust、模板）；測試傳自己的 registry 清單就不受影響。"""
    if not _builtin_loaded:
        _builtin_loaded.append(True)
        import init_items
        for it in init_items.builtin_items():
            if not any(i.name == it.name for i in REGISTRY):
                register(it)


def items(registry=None):
    if registry is None:
        _ensure_builtin()
    return list(REGISTRY if registry is None else registry)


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


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _next_marker(prev, rows, now):
    """依這次各項目狀態算出下一版標記內容（不含 updated_at）。未變的項目沿用原完成時間，才不會每次都改檔。"""
    items = dict(prev["items"])                  # 這次沒檢查的項目維持原記錄
    for r in rows:
        old = prev["items"].get(r["name"])
        if r["state"] == "done":
            same = old and old["state"] == "done" and old["version"] == r["version"]
            done_at = old["completed_at"] if same else now
        else:
            done_at = None
        items[r["name"]] = {"version": r["version"], "state": r["state"], "completed_at": done_at}
    return {"schema": SCHEMA, "skill_version": skill_version(), "items": items}


def _marker_changed(prev, nxt):
    return prev["status"] != "ok" or bool(prev["problems"]) or prev["skill_version"] != nxt["skill_version"] \
        or prev["items"] != nxt["items"]


def write_marker(ctx, marker, now=None):
    """寫 init.json（經同意與位置檢查的寫入口）；原檔損毀時先備份為 init.json.corrupt-<時間>，不直接蓋掉。"""
    require_consent(ctx.consent)
    path = marker_path(ctx.ws)
    prev = load_marker(ctx.ws)
    now = now or _now()
    if prev["status"] == "corrupt":
        stamp = re.sub(r"\D", "", now)
        bak, n = f"{path}.corrupt-{stamp}", 1
        while os.path.exists(bak):
            n += 1
            bak = f"{path}.corrupt-{stamp}-{n}"
        with open(path, "rb") as f:
            raw = f.read()
        ctx.write_text(bak, raw.decode("utf-8", errors="replace"))
    body = dict(marker, updated_at=now)
    ctx.write_text(path, json.dumps(body, ensure_ascii=False, indent=2) + "\n", overwrite=True)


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


def run(ws, dry_run=True, consent=None, registry=None, home=None, options=None, only=None, now=None):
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
    now = now or _now()
    prev = load_marker(ws)
    plan = {"applied": False, "ws": ws, "items": rows, "skill_version": skill_version(),
            "marker": {"path": prev["path"], "status": prev["status"], "reason": prev["reason"],
                       "problems": prev["problems"], "changed": False, "written": False}}
    if dry_run:
        plan["marker"]["changed"] = _marker_changed(prev, _next_marker(prev, rows, now))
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
    nxt = _next_marker(prev, rows, now)
    plan["marker"]["changed"] = _marker_changed(prev, nxt)
    if plan["marker"]["changed"]:
        write_marker(ctx, nxt, now)
        plan["marker"]["written"] = True
    return plan


def main(argv=None):
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
