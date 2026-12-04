#!/usr/bin/env python3
"""init 框架（#250）：項目註冊表、dry-run 預設、同意才寫、冪等、<ws>/.herdr-tracks/init.json 標記。

項目以註冊表掛入：init.register(init.Item(name, version, check, question, apply))。
  check(ctx) -> init.Status(state, detail, diff)    state 為 done／missing／conflict；只讀，不得寫入
  question                                         引導問題文字（dry-run 顯示）；有 questions（guided.Question）的項目由 tools/guided.py 在 TTY 逐題詢問，init 不代寫
  apply(ctx)                                       只在 state 為 missing 且使用者同意後呼叫；寫 ws 下的檔案一律用 ctx.write_text
硬規則的強制點：
  - 同意：只有 consent is True 才寫；run、apply_item、Context.write_text、write_marker 都各自檢查
  - 位置：ensure_outside_git 在 run 入口與每次 write_text 呼叫；目標在 git 工作樹內或 ws 以外就拒絕
    （唯一經 PR 進 repo 的是模板項目，它走 init_templates 在工作分支寫 .github，不經 write_text）

用法：init.py --ws <ws> [--only 項目] [--json]    使用者在 TTY 執行：互動模式（#275；同意只能來自終端機輸入）
      init.py --ws <ws> --apply --yes            只保留給非互動腳本（CI、自動化）；HERDR_TRACKS_AGENT 環境一律拒絕
無 TTY（stdin 或 stdout 任一不是 TTY）：只 dry-run 並列待回答清單。限制：刻意配置偽 TTY 的人擋不住，真正隔離靠 docker 沙箱（#154）
結束碼：0 成功（含沒有缺少項目的 dry-run）；1 有項目寫入失敗；2 拒絕或錯誤（agent 環境帶旗標或互動、未同意、ws 在 git 內、ws 不存在、項目不存在）；
        3 仍有缺少的項目（無 TTY 的待回答清單，或互動後有跳過或拒絕）
"""
import argparse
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
    questions: tuple = ()      # 引導式題目（guided.Question；#252）：非空代表答案只能由使用者在 TTY 回答，init 不代答


REGISTRY = []
NAME_RX = re.compile(r"^[a-z][a-z0-9_-]*$")


@dataclasses.dataclass
class Context:
    """傳給項目的 check／apply 的環境：ws、HOME、選項。"""
    ws: str
    home: str
    consent: Optional[bool] = None
    options: dict = dataclasses.field(default_factory=dict)


EXIT_PENDING = 3       # 無 TTY 的 dry-run 或互動後仍有缺少的項目（需使用者回答）
CONSENT_HELP = ("init：未取得使用者同意，拒絕寫入任何東西。原因：寫入必須由使用者明確同意。"
                "修正範例：使用者在終端機執行 python3 herdr-tracks/tools/init.py --ws <ws> 進入互動模式；非互動腳本（CI、自動化）才用 --apply --yes")
AGENT_FLAG_HELP = ("init：拒絕 --apply／--yes：偵測到 HERDR_TRACKS_AGENT（agent 環境）。原因：寫入的同意只能由使用者本人在終端機（TTY）輸入，"
                   "旗標是任何程序都能傳的，不算同意；--apply --yes 只保留給非互動腳本（CI、自動化）。"
                   "修正範例：請使用者在終端機自行執行 python3 -I herdr-tracks/tools/init.py --ws <ws>（互動模式）；agent 只可在無 TTY 下執行不帶 --apply 的 dry-run，或加 --json，查看計畫")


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
    if item.questions:
        import guided
        guided.validate_questions(item.questions, [q for i in reg for q in i.questions])
    reg.append(item)
    return item


_builtin_loaded = []


def _ensure_builtin():
    """第一次用到全域註冊表時，載入 init_items.PROVIDERS 的項目；任何項目被拒絕（例如名稱重複）就整批作廢並丟出錯誤。"""
    if _builtin_loaded:
        return
    import init_items
    before = len(REGISTRY)
    try:
        for it in init_items.builtin_items():
            register(it)
    except Exception:
        del REGISTRY[before:]
        raise
    _builtin_loaded.append(True)


def reset_registry():
    """清空全域註冊表，下次 items() 重新載入內建項目（測試與重新載入 PROVIDERS 用）。"""
    REGISTRY.clear()
    _builtin_loaded.clear()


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
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["LC_ALL"] = "C"                      # 錯誤訊息不受語系影響，才能可靠判定「不是 git repo」
    try:
        p = subprocess.run(["git", "-c", "safe.directory=*", "-C", probe, "rev-parse", "--absolute-git-dir"],
                           capture_output=True, text=True, env=env)
    except OSError as e:
        raise UnsafeLocation(f"無法確認 {path} 不在 git 工作樹內（git 無法執行：{e}），為安全起見拒絕寫入") from e
    if p.returncode == 0:
        return p.stdout.strip() or "(git)"
    if "not a git repository" in p.stderr:
        return None
    raise UnsafeLocation(f"無法確認 {path} 不在 git 工作樹內（git 回報：{p.stderr.strip()[:120]}），為安全起見拒絕寫入")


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


def _action(item, st):
    """有引導式題目的項目缺少時不由 init 寫入（init 沒有使用者的答案），改由 guided.py 逐題詢問。"""
    return "ask" if st.state == "missing" and item.questions else ACTION[st.state]


def _row(item, st):
    return {"name": item.name, "version": item.version, "state": st.state, "detail": st.detail, "diff": st.diff,
            "question": item.question, "action": _action(item, st)}


def run(ws, dry_run=True, consent=None, registry=None, home=None, options=None, only=None, now=None, apply_only=None):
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
        if row["state"] != "missing" or item.questions:
            continue
        if apply_only is not None and item.name not in apply_only:    # 互動模式：使用者跳過或拒絕的項目維持缺少
            row["action"] = "declined"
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


ICON = {"done": "✓", "missing": "+", "conflict": "!"}
LABEL = {"done": "已完成", "missing": "缺少", "conflict": "衝突（不覆蓋，需自行處理）"}
ACTION_LABEL = {"skip": "略過", "write": "會寫入（使用者在互動模式確認後才執行）", "manual": "不寫入，需手動處理",
                "ask": "不由 init 代寫；需使用者在終端機互動回答（python3 herdr-tracks/tools/init.py --ws <ws>）",
                "applied": "已寫入", "failed": "寫入失敗", "declined": "未寫入（使用者跳過）"}


def render(plan, footer=True):
    lines = [f"工作區：{plan['ws']}（skill 版本 {plan['skill_version']}）"]
    for r in plan["items"]:
        lines.append(f"{ICON[r['state']]} {r['name']} v{r['version']}  {LABEL[r['state']]}  → {ACTION_LABEL[r['action']]}")
        if r["detail"]:
            lines.append(f"    {r['detail']}")
        if r["state"] == "missing" and not plan["applied"]:
            lines.append(f"    問：{r['question']}")
        if r["diff"]:
            lines += ["    " + ln for ln in r["diff"].splitlines()]
    m = plan["marker"]
    if m["status"] == "corrupt":
        lines.append(f"標記 {m['path']} 損毀（{m['reason']}），不當作已完成；寫入時會先備份再重建")
    for pr in m["problems"]:
        lines.append(f"標記內有無效的項目記錄，已忽略：{pr}")
    if plan["applied"]:
        if m["written"]:
            lines.append(f"已更新標記 {m['path']}")
        elif any(r["action"] == "applied" for r in plan["items"]):
            lines.append("標記無需更新")
        else:
            lines.append("沒有變更：所有項目已完成，標記無需更新")
    elif footer:
        lines.append(f"這是 dry-run，沒有寫入任何東西。{'標記會更新。' if m['changed'] else ''}"
                     "請使用者在終端機執行 python3 herdr-tracks/tools/init.py --ws <ws> 進入互動模式（逐項詢問，預覽後輸入 y 才寫入）")
    return "\n".join(lines)


CHOICES = {"y": "y", "yes": "y", "n": "n", "no": "n", "s": "s", "skip": "s", "/skip": "s"}


def _choose(item, inp, out):
    """問一個項目 y／n／跳過；回傳 y、n、s。亂打與 Enter 都不算同意，重問；EOF 視為跳過。"""
    out.write(f"\n[{item.name}] {item.question}\n  y 同意 / n 不要 / s 跳過（該項維持缺少）\n")
    while True:
        out.write("  > ")
        out.flush()
        line = inp.readline()
        if line == "":
            return "s"
        c = CHOICES.get(line.strip().lower())
        if c:
            return c
        out.write("  請輸入 y、n 或 s（Enter 不算同意）\n")


def _preview(out, plan, items, answers, ws):
    import guided
    out.write("\n將寫入：\n")
    by = {r["name"]: r for r in plan["items"]}
    for it in items:
        r = by[it.name]
        out.write(f"  [{it.name}] {r['detail']}\n")
        for ln in r["diff"].splitlines():
            out.write(f"      {ln}\n")
    for q, v in answers:
        out.write(f"  {guided.settings_path(ws, q.key)}  ←  {v}\n")
    out.write(f"  {marker_path(ws)}  ←  更新各項目狀態（跳過的項目記為 missing）\n")


def interact(ws, inp, out, home=None, registry=None, only=None, env=None, options=None, now=None):
    """互動模式（#275）：同意只能來自 TTY 輸入。agent 環境與非 TTY 輸入一律拒絕（先於任何讀取與寫入）。
    流程：顯示整份計畫 → 逐項問 y／n／跳過（引導式題目逐題問，沿用 guided 的驗證與重問）→ 預覽寫入位置與內容 → 輸入 y 才寫入。
    回傳 {plan, approved, answered, skipped, written, code}；code：0 全部完成、1 有項目寫入失敗、3 仍有缺少的項目。"""
    import guided
    if guided.is_agent(env):
        raise guided.AgentRefused(
            f"拒絕互動：偵測到 {guided.AGENT_ENV}（agent 環境）。原因：寫入的同意只能由使用者本人在終端機（TTY）輸入，agent 不得代答、不得套預設。"
            f"修正範例：請使用者在終端機自行執行 {interactive_command(ws)}（agent 只可在無 TTY 下執行不帶 --apply 的 dry-run，或加 --json，查看計畫）")
    if not (hasattr(inp, "isatty") and inp.isatty()):
        raise guided.NotInteractive(
            "拒絕互動：輸入不是 TTY。原因：同意只能由使用者在終端機輸入，管線、檔案與 agent 無法代答。"
            f"修正範例：請使用者在終端機自行執行 {interactive_command(ws)}")
    ws = os.path.abspath(ws)
    home = home or os.path.expanduser("~")
    plan = run(ws, dry_run=True, registry=registry, home=home, options=options, only=only, now=now)
    out.write(render(plan, footer=False) + "\n")
    by_name = {i.name: i for i in items(registry)}
    approved, answers, skipped = [], [], []
    for row in plan["items"]:
        if row["state"] != "missing":
            continue
        item = by_name[row["name"]]
        if item.questions:
            out.write(f"\n[{item.name}] {item.question}\n")
            for q in item.questions:
                if guided._load(ws, q)[0] != "absent":
                    continue
                v = guided._ask_one(q, inp, out, guided.default_for(q, ws))
                if v is guided.SKIPPED:
                    skipped.append(item.name)
                else:
                    answers.append((q, v))
        elif _choose(item, inp, out) == "y":
            approved.append(item)
        else:
            skipped.append(item.name)
    pending = bool(skipped)
    marker_only = not approved and not answers and not pending and plan["marker"]["changed"]
    res = {"plan": plan, "approved": [i.name for i in approved], "answered": [q.id for q, _ in answers],
           "skipped": sorted(set(skipped)), "written": False}
    if approved or answers or marker_only:
        _preview(out, plan, approved, answers, ws)
        out.write("同意寫入嗎？[y/N] ")
        out.flush()
        answer = inp.readline().strip().lower()
        out.write("\n")
        if answer in ("y", "yes"):
            ctx = Context(ws, home, True, dict(options or {}))
            if answers:
                guided.write_answers(ctx, answers)
            res["plan"] = run(ws, dry_run=False, consent=True, registry=registry, home=home, options=options, only=only,
                              now=now, apply_only={i.name for i in approved})
            res["written"] = True
            out.write(render(res["plan"]) + "\n")
    final = res["plan"]
    if final.get("failed"):
        res["code"] = 1
    else:
        res["code"] = 3 if any(r["state"] == "missing" for r in final["items"]) else 0
    return res


def interactive_command(ws):
    return f"python3 -I herdr-tracks/tools/init.py --ws {ws}"


def _pending_rows(ws, home, only):
    import guided
    its = [i for i in items() if only is None or i.name in only]
    return guided.pending_list(ws, home, its)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="init：逐項檢查並設定 herdr-tracks 工作區。使用者在終端機（TTY）直接執行（不帶旗標）進入互動模式：先顯示計畫，逐項詢問，"
                    "預覽後輸入 y 才寫入。無 TTY 只 dry-run 並列出待回答清單（結束碼 3）。",
        allow_abbrev=False)     # 旗標縮寫（--app、--ye）不認得，政策的字串比對才擋得住 --apply、--yes（#275）
    ap.add_argument("--ws", required=True, help="<name>_ws 工作區根（需已存在，且不在任何 git 工作樹內）")
    ap.add_argument("--apply", action="store_true", help="非互動腳本（CI、自動化）用：要寫入（仍需 --yes）；HERDR_TRACKS_AGENT 環境一律拒絕")
    ap.add_argument("--yes", action="store_true", help="非互動腳本（CI、自動化）用：明確同意寫入；HERDR_TRACKS_AGENT 環境一律拒絕")
    ap.add_argument("--only", action="append", help="只處理這個項目（可重複）")
    ap.add_argument("--home", default=os.path.expanduser("~"), help="agent 信任設定所在的家目錄")
    ap.add_argument("--base", help="src 的預設分支（模板項目用；預設取 origin/HEAD）")
    ap.add_argument("--config", help="herdr-tracks 設定檔；有些題目的建議預設值要唯讀查詢 repo，帳號取自 [forge.accounts]（沒給就不查、不給預設）")
    ap.add_argument("--json", action="store_true", help="輸出 JSON（不進互動模式）")
    a = ap.parse_args(argv)
    if a.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(a.config)
    import guided
    if (a.apply or a.yes) and guided.is_agent():
        print(AGENT_FLAG_HELP.replace("<ws>", os.path.abspath(a.ws)), file=sys.stderr)
        return 2
    if a.apply and not a.yes:
        print(CONSENT_HELP, file=sys.stderr)
        return 2
    options = {"base": a.base} if a.base else None
    try:
        if a.apply and a.yes:     # 非互動腳本路徑：旗標就是同意；agent 環境已在上面拒絕
            plan = run(a.ws, dry_run=False, consent=True, home=a.home, options=options, only=a.only)
            print(json.dumps(plan, ensure_ascii=False) if a.json else render(plan))
            return 1 if plan.get("failed") else 0
        if sys.stdin.isatty() and sys.stdout.isatty() and not a.json:
            res = interact(a.ws, sys.stdin, sys.stdout, home=a.home, only=a.only, options=options)
            return res["code"]
        plan = run(a.ws, dry_run=True, home=a.home, options=options, only=a.only)
        rows = _pending_rows(plan["ws"], a.home, a.only)
        code = EXIT_PENDING if any(r["state"] == "missing" for r in plan["items"]) else 0
    except InitError as e:
        print(f"init：{e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(dict(plan, pending=rows, exit_code=code, answer_with=interactive_command(plan["ws"])), ensure_ascii=False))
    else:
        text = render(plan)
        if rows:
            text += "\n\n" + guided.render_pending(plan["ws"], rows, interactive_command(plan["ws"]))
        print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
