#!/usr/bin/env python3
__doc__ = """issue team 版面腳本（#271）：一個 issue 開啟的所有 herdr agent 放在同一個 `i<n>` tab，版面固定、只由本檔建立。

版面：左側 lead 佔滿高度；右側由上到下依角色槽位固定排列：
  researcher（研究類才有）、builder、tester、reviewer-spec、reviewer-standards。
同角色的額外實例（key 為 `<角色>#<序號>`，例如第二個 tester）往下追加在最底，不重排既有 pane。
每個 worker pane 至少 16 行（#522）：依 lead 高度算每欄容量（高度 // 16），超過就由 lead 向右開新欄，
依 column 順序由左而右、由上而下排成多欄（只用 split／swap／close，不關既有 agent pane）；
tab 矮於 16 行時不建立、寫入 layout log 並結束碼 1。pane 數超過警示門檻（預設 8）只印警告，仍然建立。

位置表 `<box>/team-<n>.layout.json`：角色 key → pane id，與右側由上到下的順序；重啟時重用同一位置：
舊 pane 還在就回傳它（同 pane 重新 start），已消失就依順序補在原位；表損毀就從 herdr 現況重建並記錄。
只處理標籤為 `i<n>` 的 tab（herdr 可能在標籤前加圖示，取最後一個以空白分隔的字）；agent 命名維持 `i<n>-<cli>-<role>`。
所有 pane 一律 --no-focus。herdr 以注入的 run(argv)->(rc, out) 呼叫（argv 不含 herdr 本身），測試用假的；
`--machine` 時所有呼叫都轉發到該已存 SSH machine。

用法：team_layout.py ensure --tab i7 --role builder --box <box> [--instance 2] [--workspace W] [--machine M]
                              [--cwd C] [--env K=V] [--research] [--ratio 0.5] [--warn-panes 8]
      team_layout.py retire --tab i7 --role tester --box <box> [--instance N]   關閉該位置的 pane（重啟前先關舊的）
      team_layout.py forget --issue 7 --box <box>                              刪除位置表（整組關閉時，#233）
      team_layout.py show   --tab i7 --box <box>
結束碼：0 成功（stdout 為 JSON）；1 錯誤（非 i<n> tab、不合法角色、lead 位消失、tab 矮於 16 行等）。
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402

LEAD = "lead"
RIGHT_ROLES = ("researcher", "builder", "tester", "reviewer-spec", "reviewer-standards", "reviewer-final")
ROLES = (LEAD,) + RIGHT_ROLES
DEFAULT_RATIO = 0.5
DEFAULT_WARN_PANES = 8
MIN_ROWS = 16
MIN_COLS = 60
MIN_LEAD_COLS = 40
RESIZE_SLACK = 1
VERSION = 1


class TeamLayoutError(Exception):
    pass


def issue_of_label(label):
    parts = (label or "").split()
    m = re.fullmatch(r"i(\d+)", parts[-1]) if parts else None
    return int(m.group(1)) if m else None


def slot_key(role, instance=1):
    if role not in ROLES:
        raise TeamLayoutError(f"不合法的角色：{role!r}（可用：{', '.join(ROLES)}）")
    if instance < 1:
        raise TeamLayoutError("instance 必須 >= 1")
    return role if instance == 1 else f"{role}#{instance}"


def split_key(key):
    role, _, inst = key.partition("#")
    return role, int(inst) if inst else 1


def rank(key):
    return ROLES.index(split_key(key)[0])


def plan_insert(column, key):
    if split_key(key)[1] > 1:
        return len(column)
    idx = 0
    for i, k in enumerate(column):
        if split_key(k)[1] == 1 and rank(k) < rank(key):
            idx = i + 1
    return idx


def border_targets(y0, height, k):
    return [y0 + round((j + 1) * height / k) for j in range(k - 1)]


def grid(order, ncols):
    return [[order[i] for i in range(j, len(order), ncols)] for j in range(ncols)]


def columns_of(rects, panes):
    xs = sorted({rects[p]["x"] for p in panes if p in rects})
    return [sorted((p for p in panes if p in rects and rects[p]["x"] == x), key=lambda p: rects[p]["y"]) for x in xs]


def table_path(box, n):
    return os.path.join(box, f"team-{n}.layout.json")


def log_path(box, n):
    return os.path.join(box, f"team-{n}.layout.log")


def new_table(n, tab_id, workspace, machine, research, ratio):
    return {"version": VERSION, "issue": n, "tab": f"i{n}", "tab_id": tab_id, "workspace": workspace,
            "machine": machine, "research": bool(research), "ratio": ratio, "slots": {}, "column": []}


def valid_table(t, n):
    return (isinstance(t, dict) and t.get("version") == VERSION and t.get("issue") == n
            and isinstance(t.get("slots"), dict) and isinstance(t.get("column"), list)
            and all(isinstance(v, str) for v in t["slots"].values())
            and all(isinstance(k, str) and k in t["slots"] for k in t["column"])
            and LEAD not in t["column"]
            and all(k == LEAD or _key_ok(k) for k in t["slots"]))


def _key_ok(k):
    try:
        slot_key(*split_key(k))
        return True
    except TeamLayoutError:
        return False


def load_table(box, n):
    p = table_path(box, n)
    if not os.path.exists(p):
        return None, None
    try:
        with open(p, encoding="utf-8") as f:
            t = json.load(f)
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return None, f"位置表無法讀取：{e}"
    if not valid_table(t, n):
        return None, "位置表結構不合法"
    return t, None


def save_table(box, n, t):
    os.makedirs(box, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=box, prefix=f".team-{n}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(t, f, ensure_ascii=False, indent=1)
    os.replace(tmp, table_path(box, n))


def forget(box, n):
    gone = False
    for p in (table_path(box, n), log_path(box, n)):
        try:
            os.remove(p)
            gone = True
        except FileNotFoundError:
            pass
    return gone


def record(box, n, msg):
    os.makedirs(box, exist_ok=True)
    with open(log_path(box, n), "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}\n")


def subprocess_run(argv):
    p = bounded_run.capture(["herdr", *argv])
    return p.returncode, (p.stdout if p.returncode == 0 else (p.stderr or p.stdout))


class Herdr:
    def __init__(self, run=None, machine=None, workspace=None):
        self.run, self.machine, self.workspace = run or subprocess_run, machine, workspace

    def call(self, *args):
        argv = (["--machine", self.machine] if self.machine else []) + [str(a) for a in args]
        rc, out = self.run(argv)
        if rc != 0:
            raise TeamLayoutError(f"herdr {' '.join(args[:3])} 失敗：{(out or '').strip()[:200]}")
        try:
            return json.loads(out)["result"] if (out or "").strip() else {}
        except (ValueError, KeyError, TypeError):
            raise TeamLayoutError(f"herdr {' '.join(args[:3])} 輸出無法解析")

    def _ws(self):
        return ["--workspace", self.workspace] if self.workspace else []

    def find_tab(self, n):
        for t in self.call("tab", "list", *self._ws()).get("tabs", []):
            if issue_of_label(t.get("label")) == n:
                return t["tab_id"]
        return None

    def tab_panes(self, tab_id):
        return [p["pane_id"] for p in self.call("pane", "list", *self._ws()).get("panes", []) if p.get("tab_id") == tab_id]

    def agents(self, tab_id):
        return [a for a in self.call("agent", "list").get("agents", []) if a.get("tab_id") == tab_id]

    def create_tab(self, label, cwd=None, env=()):
        a = ["tab", "create", *self._ws(), "--label", label, "--no-focus"]
        a += ["--cwd", cwd] if cwd else []
        for e in env:
            a += ["--env", e]
        r = self.call(*a)
        if not (r.get("root_pane") or {}).get("pane_id"):
            raise TeamLayoutError("herdr tab create 沒有回傳根 pane")
        return (r.get("tab") or {}).get("tab_id"), r["root_pane"]["pane_id"]

    def split(self, pane, direction, ratio, cwd=None, env=()):
        a = ["pane", "split", "--pane", pane, "--direction", direction, "--ratio", f"{ratio:.4f}", "--no-focus"]
        a += ["--cwd", cwd] if cwd else []
        for e in env:
            a += ["--env", e]
        return self.call(*a)["pane"]["pane_id"]

    def layout(self, pane):
        return self.call("pane", "layout", "--pane", pane)["layout"]

    def close(self, pane):
        self.call("pane", "close", pane)

    def swap(self, source, target):
        self.call("pane", "swap", "--source-pane", source, "--target-pane", target)

    def resize(self, pane, direction, amount):
        self.call("pane", "resize", "--pane", pane, "--direction", direction, "--amount", f"{amount:.4f}")


def equalize(h, panes, max_steps=None, floor=0):
    k = len(panes)
    if k < 2:
        return
    for _ in range(max_steps or 6 * k):
        lay = h.layout(panes[0])
        rects = {p["pane_id"]: p["rect"] for p in lay["panes"]}
        col = sorted((p for p in panes if p in rects), key=lambda p: rects[p]["y"])
        if len(col) < 2:
            return
        y0 = rects[col[0]]["y"]
        total = rects[col[-1]]["y"] + rects[col[-1]]["height"] - y0
        moved = False
        for j, target in enumerate(border_targets(y0, total, len(col))):
            r = rects[col[j]]
            border = r["y"] + r["height"]
            d = target - border
            if d == 0 or (abs(d) <= 1 and min(r["height"], rects[col[j + 1]]["height"]) >= floor):
                continue
            sp = next((s for s in lay.get("splits", []) if s.get("direction") == "down" and s["rect"]["x"] == r["x"]
                       and s["rect"]["y"] <= border <= s["rect"]["y"] + s["rect"]["height"]
                       and abs(s["rect"]["y"] + round(s["ratio"] * s["rect"]["height"]) - border) <= 1), None)
            if not sp:
                continue
            amt = abs((target - sp["rect"]["y"]) / sp["rect"]["height"] - sp["ratio"])
            if d > 0:
                h.resize(col[j], "down", amt)
            else:
                h.resize(col[j + 1], "up", amt)
            moved = True
            break
        if not moved:
            return


def widen(h, lead, tops, ratio, max_steps=None):
    panes = [lead] + list(tops)
    if len(panes) < 2:
        return
    for _ in range(max_steps or 6 * len(panes)):
        lay = h.layout(lead)
        rects = {p["pane_id"]: p["rect"] for p in lay["panes"]}
        row = sorted((p for p in panes if p in rects), key=lambda p: rects[p]["x"])
        if len(row) < 2:
            return
        x0 = rects[row[0]]["x"]
        total = rects[row[-1]]["x"] + rects[row[-1]]["width"] - x0
        lead_w = round(ratio * total)
        targets = [x0 + lead_w] + [x0 + lead_w + round((j + 1) * (total - lead_w) / (len(row) - 1))
                                   for j in range(len(row) - 2)]
        moved = False
        for j, target in reversed(list(enumerate(targets))):
            r = rects[row[j]]
            border = r["x"] + r["width"]
            d = target - border
            if abs(d) <= 1:
                continue
            sp = next((s for s in lay.get("splits", []) if s.get("direction") == "right"
                       and s["rect"]["y"] <= r["y"] < s["rect"]["y"] + s["rect"]["height"]
                       and s["rect"]["x"] <= border <= s["rect"]["x"] + s["rect"]["width"]
                       and abs(s["rect"]["x"] + round(s["ratio"] * s["rect"]["width"]) - border) <= 1), None)
            if not sp:
                continue
            amt = abs(d) / sp["rect"]["width"]
            if d > 0:
                h.resize(row[j], "right", amt)
            else:
                h.resize(row[j + 1], "left", amt)
            moved = True
            break
        if not moved:
            return


def reflow(h, lead, order, slots, new_key, ncols, current, cwd=None, env=()):
    target = grid(order, ncols)
    cells = [list(c) for c in current]
    while len(cells) < ncols:
        cells.insert(0, [h.split(lead, "right", 0.5, cwd, env)])
    base = len(cells) - ncols
    for j in range(ncols):
        col = cells[base + j]
        while len(col) < len(target[j]):
            col.append(h.split(col[-1], "down", 0.5, cwd, env))
    live = {slots[k] for k in order if k != new_key}
    spare = [p for col in cells for p in col if p not in live]
    slots[new_key] = spare[0]
    pos = {p: (ci, ri) for ci, col in enumerate(cells) for ri, p in enumerate(col)}
    for j in range(ncols):
        for r, key in enumerate(target[j]):
            want, ci = slots[key], base + j
            have = cells[ci][r]
            if have == want:
                continue
            wc, wr = pos[want]
            h.swap(want, have)
            cells[ci][r], cells[wc][wr] = want, have
            pos[want], pos[have] = (ci, r), (wc, wr)
    for ci, col in enumerate(cells):
        keep = len(target[ci - base]) if ci >= base else 0
        for p in col[keep:]:
            h.close(p)
    final = [[slots[k] for k in col] for col in target]
    for col in final:
        equalize(h, col, floor=MIN_ROWS)
    return final


def fit_ratio(tab_w, ratio, ncols):
    col = MIN_COLS + RESIZE_SLACK * (2 if ncols > 1 else 1)
    if (tab_w - round(ratio * tab_w)) // ncols >= (col if ncols > 1 else MIN_COLS):
        return ratio
    lead_w = tab_w - col * ncols
    return lead_w / tab_w if lead_w >= MIN_LEAD_COLS + RESIZE_SLACK else None


def _tab_width(rects):
    return max(r["x"] + r["width"] for r in rects.values()) - min(r["x"] for r in rects.values())


def _rebalance(h, t):
    lead = t["slots"].get(LEAD)
    workers = [t["slots"][k] for k in t["column"]]
    if not lead or not workers:
        return
    rects = {p["pane_id"]: p["rect"] for p in h.layout(lead)["panes"]}
    current = columns_of(rects, workers)
    if not current:
        return
    ratio = t.get("ratio", DEFAULT_RATIO)
    fitted = fit_ratio(_tab_width(rects), ratio, len(current))
    narrow = min(rects[c[0]]["width"] for c in current) < MIN_COLS
    if fitted is None or (fitted == ratio and not narrow):
        return
    t["ratio"] = fitted
    widen(h, lead, [c[0] for c in current], fitted)


def rebalance(tab, box, *, workspace=None, machine=None, run=None):
    n = issue_of_label(tab)
    if n is None:
        return False
    t, _ = load_table(box, n)
    if not t or LEAD not in t["slots"] or not t["column"]:
        return False
    h = Herdr(run, machine, workspace)
    tab_id = h.find_tab(n)
    if tab_id is None or tab_id != t.get("tab_id"):
        return False
    live = set(h.tab_panes(tab_id))
    if t["slots"][LEAD] not in live:
        return False
    t["column"] = [k for k in t["column"] if t["slots"].get(k) in live]
    before = t.get("ratio")
    _rebalance(h, t)
    if t.get("ratio") == before:
        return False
    save_table(box, n, t)
    return True


KEEP = (LEAD, "builder")
BLOCKED = "blocked"


def _finished(t):
    f = t.get("finished")
    return [k for k in f if isinstance(k, str) and k in t["slots"] and k not in KEEP] if isinstance(f, list) else []


def _retire_finished(h, t, box, n, tab_id, names=(), only=None):
    keys = [k for k in _finished(t) if only is None or k in only]
    wanted = set(names)
    if not keys and not wanted:
        return []
    agents = h.agents(tab_id)
    blocked = {a.get("pane_id") for a in agents if a.get("agent_status") == BLOCKED}
    out, closed = [], set()
    for k in keys:
        pane = t["slots"][k]
        if pane in blocked:
            record(box, n, f"{k}（pane {pane}）已完成但 agent 狀態為 {BLOCKED}（等待處理），不收")
            continue
        try:
            h.close(pane)
        except TeamLayoutError as e:
            record(box, n, f"{k}（pane {pane}）已完成但關閉失敗，不收：{e}")
            continue
        del t["slots"][k]
        t["column"] = [c for c in t["column"] if c != k]
        closed.add(pane)
        out.append(k)
        record(box, n, f"收掉已完成的 {k}（pane {pane}）；狀態檔與結果檔保留")
    held = set(t["slots"].values())
    for a in agents:
        pane = a.get("pane_id")
        if a.get("name") not in wanted or not pane or pane in held or pane in closed:
            continue
        if pane in blocked:
            record(box, n, f"已完成的 {a['name']}（pane {pane}）agent 狀態為 {BLOCKED}（等待處理），不收")
            continue
        try:
            h.close(pane)
        except TeamLayoutError as e:
            record(box, n, f"已完成的 {a['name']}（pane {pane}）關閉失敗：{e}")
            continue
        out.append(a["name"])
        record(box, n, f"收掉已完成的 {a['name']}（pane {pane}，不在位置表）")
    t["finished"] = _finished(t)
    return out


def _mark(tab, box, keys, workspace, machine, run):
    n = issue_of_label(tab)
    if n is None:
        raise TeamLayoutError(f"只處理 `i<n>` 命名的 tab：{tab!r}")
    t, _ = load_table(box, n)
    if not t:
        return None
    h = Herdr(run, machine, workspace)
    tab_id = h.find_tab(n)
    if tab_id is None or tab_id != t.get("tab_id"):
        return None
    live = set(h.tab_panes(tab_id))
    for k in [k for k, p in t["slots"].items() if p not in live and k != LEAD]:
        del t["slots"][k]
    t["column"] = [k for k in t["column"] if k in t["slots"]]
    marks = [k for k in keys if k in t["slots"] and k not in KEEP]
    t["finished"] = list(dict.fromkeys(_finished(t) + marks))
    return h, t, n, tab_id


def mark_finished(tab, box, keys, *, workspace=None, machine=None, run=None):
    got = _mark(tab, box, keys, workspace, machine, run)
    if not got:
        return []
    _, t, n, _ = got
    save_table(box, n, t)
    return list(t["finished"])


def retire_finished(tab, box, keys, *, names=(), workspace=None, machine=None, run=None):
    got = _mark(tab, box, keys, workspace, machine, run)
    if not got:
        return []
    h, t, n, tab_id = got
    out = _retire_finished(h, t, box, n, tab_id, names, only=set(keys))
    save_table(box, n, t)
    return out


def _refuse(box, n, msg):
    record(box, n, msg)
    raise TeamLayoutError(msg)


def _rebuild(h, n, box, tab_id, research, ratio, reason):
    t = new_table(n, tab_id, h.workspace, h.machine, research, ratio)
    live = set(h.tab_panes(tab_id))
    found = {}
    for a in h.agents(tab_id):
        role = role_of_agent(a.get("name"))
        if role and a.get("pane_id") in live and re.match(rf"i{n}-", a.get("name") or ""):
            found.setdefault(role, a["pane_id"])
    if LEAD not in found and live:
        lay = h.layout(sorted(live)[0])
        rects = {p["pane_id"]: p["rect"] for p in lay["panes"]}
        found[LEAD] = min(rects, key=lambda p: (rects[p]["x"], rects[p]["y"]))
    t["slots"] = found
    t["column"] = sorted((r for r in found if r != LEAD), key=rank)
    if reason:
        record(box, n, f"重建位置表：{reason}；以 herdr 現況還原 {sorted(found)}")
    return t


def ensure_slot(tab, role, box, *, instance=1, workspace=None, machine=None, cwd=None, env=(), research=False,
                ratio=DEFAULT_RATIO, warn_panes=DEFAULT_WARN_PANES, run=None, warn=None):
    n = issue_of_label(tab)
    if n is None:
        raise TeamLayoutError(f"只處理 `i<n>` 命名的 tab：{tab!r}")
    key = slot_key(role, instance)
    if role == "researcher" and not research:
        raise TeamLayoutError("researcher 位只在研究類 issue 才有（加 --research）")
    if not 0.05 <= ratio <= 0.95:
        raise TeamLayoutError("ratio 必須在 0.05 到 0.95 之間")
    h = Herdr(run, machine, workspace)
    warnings = []
    tab_id = h.find_tab(n)
    created = False
    t, problem = load_table(box, n)
    if tab_id is None:
        t = None
        if problem:
            record(box, n, f"位置表損毀且 tab 已不存在，重新建立：{problem}")
            warnings.append(problem)
        if key != LEAD:
            ensure_slot(tab, LEAD, box, workspace=workspace, machine=machine, cwd=cwd, env=env, research=research,
                        ratio=ratio, warn_panes=warn_panes, run=run, warn=warn)
            return ensure_slot(tab, role, box, instance=instance, workspace=workspace, machine=machine, cwd=cwd,
                               env=env, research=research, ratio=ratio, warn_panes=warn_panes, run=run, warn=warn)
        tab_id, root = h.create_tab(f"i{n}", cwd, env)
        t = new_table(n, tab_id, workspace, machine, research, ratio)
        t["slots"][LEAD] = root
        save_table(box, n, t)
        return {"pane_id": root, "tab_id": tab_id, "created": True, "warnings": warnings}
    if t is None:
        if problem:
            warnings.append(problem)
        t = _rebuild(h, n, box, tab_id, research, ratio, problem or "位置表不存在")
    if t.get("tab_id") != tab_id:
        t["tab_id"] = tab_id
    live = set(h.tab_panes(tab_id))
    for k in [k for k, p in t["slots"].items() if p not in live]:
        del t["slots"][k]
    t["column"] = [k for k in t["column"] if k in t["slots"]]
    if key in t["slots"]:
        _rebalance(h, t)
        save_table(box, n, t)
        return {"pane_id": t["slots"][key], "tab_id": tab_id, "created": False, "warnings": warnings}
    if LEAD not in t["slots"]:
        raise TeamLayoutError(f"i{n} 的 lead 位已消失，不自動重建（lead 是版面的根）；請人工處理")
    column = t["column"]
    idx = plan_insert(column, key)
    lead = t["slots"][LEAD]
    rects = {p["pane_id"]: p["rect"] for p in h.layout(lead)["panes"]}
    tab_h = rects[lead]["height"]
    cap = tab_h // MIN_ROWS
    if cap < 1:
        _refuse(box, n, f"i{n} tab 只有 {tab_h} 行，放不下至少 {MIN_ROWS} 行的 {key} pane；未建立，請放大終端機後重試")
    ncols = -(-(len(column) + 1) // cap)
    tab_w = _tab_width(rects)
    lead_ratio = t.get("ratio", ratio) if column else ratio
    fitted = fit_ratio(tab_w, lead_ratio, ncols)
    if fitted is None and _finished(t):
        retired = _retire_finished(h, t, box, n, tab_id)
        save_table(box, n, t)
        if retired:
            return ensure_slot(tab, role, box, instance=instance, workspace=workspace, machine=machine, cwd=cwd,
                               env=env, research=research, ratio=ratio, warn_panes=warn_panes, run=run, warn=warn)
    if fitted is None:
        col_w =(tab_w - round(lead_ratio * tab_w)) // ncols
        _refuse(box, n, f"i{n} tab 寬 {tab_w}，worker 欄寬只有 {col_w}（{ncols} 欄），lead 縮到下限 {MIN_LEAD_COLS} "
                        f"後每欄仍低於下限 {MIN_COLS}，核准提示會折行並被收合；{key} 未建立，請放大終端機後重試")
    current = columns_of(rects, [t["slots"][k] for k in column])
    if isinstance(t.get("finished"), list):
        t["finished"] = [k for k in t["finished"] if k != key]
    if ncols == 1 and len(current) <= 1:
        if not column:
            new = h.split(lead, "right", fitted, cwd, env)
            t["ratio"] = fitted
        elif idx == 0:
            top = t["slots"][column[0]]
            new = h.split(top, "down", 0.5, cwd, env)
            h.swap(new, top)
        else:
            new = h.split(t["slots"][column[idx - 1]], "down", 0.5, cwd, env)
        column.insert(idx, key)
        t["slots"][key] = new
        t["research"] = bool(t.get("research") or research)
        save_table(box, n, t)
        equalize(h, [t["slots"][k] for k in column], floor=MIN_ROWS)
        if fitted != t.get("ratio", fitted):
            t["ratio"] = fitted
            save_table(box, n, t)
            widen(h, lead, [t["slots"][column[0]]], fitted)
    else:
        t["ratio"] = fitted
        column.insert(idx, key)
        final = reflow(h, lead, column, t["slots"], key, ncols, current, cwd, env)
        new = t["slots"][key]
        t["research"] = bool(t.get("research") or research)
        save_table(box, n, t)
        widen(h, lead, [c[0] for c in final], t.get("ratio", ratio))
    if len(column) > warn_panes:
        msg = f"i{n} 右側已有 {len(column)} 個 pane（警示門檻 {warn_panes}）；仍然建立"
        warnings.append(msg)
        record(box, n, msg)
        (warn or (lambda m: print(f"警告：{m}", file=sys.stderr)))(msg)
    return {"pane_id": new, "tab_id": tab_id, "created": True, "warnings": warnings}


def retire_slot(tab, role, box, *, instance=1, workspace=None, machine=None, run=None):
    n = issue_of_label(tab)
    if n is None:
        raise TeamLayoutError(f"只處理 `i<n>` 命名的 tab：{tab!r}")
    key = slot_key(role, instance)
    if key == LEAD:
        raise TeamLayoutError("lead 位不可 retire（整組關閉走 coordinator）")
    t, _ = load_table(box, n)
    if not t or key not in t["slots"]:
        return False
    h = Herdr(run, machine, workspace)
    pane = t["slots"].pop(key)
    t["column"] = [k for k in t["column"] if k != key]
    try:
        h.close(pane)
    except TeamLayoutError:
        pass
    save_table(box, n, t)
    return True


def role_of_agent(name):
    m = re.fullmatch(r"i\d+-[a-z0-9]+-(.+?)(?:-r\d+)?", name or "")
    if not m:
        return None
    role = m.group(1).replace("review-", "reviewer-")
    return role if role in ROLES else None


def main(argv=None, run=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ensure", "retire", "show"):
        p = sub.add_parser(name)
        p.add_argument("--tab", required=True)
        p.add_argument("--box", required=True)
        p.add_argument("--workspace")
        p.add_argument("--machine")
        if name != "show":
            p.add_argument("--role", required=True)
            p.add_argument("--instance", type=int, default=1)
    e = sub.choices["ensure"]
    e.add_argument("--cwd")
    e.add_argument("--env", action="append", default=[])
    e.add_argument("--research", action="store_true")
    e.add_argument("--ratio", type=float, default=DEFAULT_RATIO)
    e.add_argument("--warn-panes", type=int, default=DEFAULT_WARN_PANES)
    f = sub.add_parser("forget")
    f.add_argument("--issue", type=int, required=True)
    f.add_argument("--box", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "ensure":
            r = ensure_slot(a.tab, a.role, a.box, instance=a.instance, workspace=a.workspace, machine=a.machine,
                            cwd=a.cwd, env=a.env, research=a.research, ratio=a.ratio, warn_panes=a.warn_panes, run=run)
        elif a.cmd == "retire":
            r = {"retired": retire_slot(a.tab, a.role, a.box, instance=a.instance, workspace=a.workspace,
                                        machine=a.machine, run=run)}
        elif a.cmd == "forget":
            r = {"forgotten": forget(a.box, a.issue)}
        else:
            n = issue_of_label(a.tab)
            if n is None:
                raise TeamLayoutError(f"只處理 `i<n>` 命名的 tab：{a.tab!r}")
            t, problem = load_table(a.box, n)
            r = {"table": t, "problem": problem}
    except TeamLayoutError as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 1
    print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
