#!/usr/bin/env python3
__doc__ = """issue team 版面腳本（#271）：一個 issue 開啟的所有 herdr agent 放在同一個 `i<n>` tab，版面固定、只由本檔建立。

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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import background_view  # noqa: E402
import bounded_run  # noqa: E402
import herdr_space  # noqa: E402

LEAD = "lead"
LEFT = (LEAD, "reviewer-spec", "reviewer-standards")
ROLES = (LEAD, "researcher", "builder", "tester", "reviewer-spec", "reviewer-standards", "reviewer-final")
DEFAULT_RATIO = 0.5
DEFAULT_WARN_PANES = 8
MIN_ROWS = 16
MIN_COLS = 60
MIN_WIDTH = 2 * (MIN_COLS + 2)
MIN_HEIGHT = len(LEFT) * MIN_ROWS
WINDOW_SMALL = f"視窗太小，至少需要寬 {MIN_WIDTH} 字、高 {MIN_HEIGHT} 行"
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


def role_columns(order):
    left = [LEAD]
    right = []
    for key in order:
        (left if split_key(key)[0] in LEFT else right).append(key)
    return [left, right]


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


def registered(box, n, row, slot=None):
    table, _ = load_table(box, n)
    if not table or not table.get("tab_id") or table["tab_id"] != row.get("tab_id"):
        return False
    if row.get("workspace_id") and table.get("workspace") and row["workspace_id"] != table["workspace"]:
        return False
    pane = row.get("pane_id")
    return bool(pane) and (pane == table["slots"].get(slot) if slot else pane in table["slots"].values())


def survey(own, table, agents, panes=None, *, keep_shared=False):
    workspace, tab = table.get("workspace"), table.get("tab_id")

    def local(row):
        return not workspace or (row.get("workspace_id") or workspace) == workspace

    agents = [a for a in agents if a.get("pane_id") and local(a)]
    rows = agents if panes is None else [p for p in panes if local(p)]
    live = {r["pane_id"] for r in rows if tab and r.get("tab_id") == tab}
    names = {a["pane_id"]: a.get("name") or "" for a in agents if a["pane_id"] in live}
    recorded = live & set(table["slots"].values())
    unrecorded = live - recorded
    team = {p for p in unrecorded if names.get(p, "").startswith(own)}
    if keep_shared and any(p in names for p in unrecorded - team):
        team = set()
    stray = [a for a in agents if workspace and a["pane_id"] not in live and (a.get("name") or "").startswith(own)]
    return {"names": names, "recorded": recorded, "team": team, "unknown": unrecorded - team, "stray": stray}


def describe_unconfirmed(pane, name=None):
    return f"pane {pane}（{name or '沒有 agent'}，無法確認歸屬）"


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

    def find_tab(self, n, box=None):
        code = herdr_space.box_code(box)
        if code:
            table, _ = load_table(box, n)
            if not table or not table.get("tab_id") or table.get("machine") != self.machine:
                return None
            if self.workspace and table.get("workspace") != self.workspace:
                return None
        for t in self.call("tab", "list", *self._ws()).get("tabs", []):
            if code:
                if t["tab_id"] == table["tab_id"]:
                    return t["tab_id"]
            elif issue_of_label(t.get("label")) == n:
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


def reflow(h, t, target, rects, ratio, cwd, env):
    slots = t["slots"]
    cells = columns_of(rects, slots.values())
    if len(cells) == 1 and target[1]:
        anchor = slots.get(LEAD, cells[0][0])
        cells = [[anchor], [h.split(anchor, "right", ratio, cwd, env)], cells[0][1:]]
        t["ratio"] = ratio
    for col, roles in zip(cells, target):
        while len(col) < len(roles):
            col.append(h.split(col[-1], "down", DEFAULT_RATIO, cwd, env))
    live = set(slots.values())
    spare = [p for col in cells for p in col if p not in live]
    pos = {p: (i, j) for i, col in enumerate(cells) for j, p in enumerate(col)}
    for i, roles in enumerate(target):
        for j, key in enumerate(roles):
            if key not in slots:
                slots[key] = spare.pop()
            want = slots[key]
            have = cells[i][j]
            if want != have:
                src_col, src_row = pos[want]
                h.swap(want, have)
                cells[i][j], cells[src_col][src_row] = want, have
                pos[want], pos[have] = (i, j), (src_col, src_row)
    for pane in spare:
        h.close(pane)


def _tab_width(rects):
    return max(r["x"] + r["width"] for r in rects.values()) - min(r["x"] for r in rects.values())


def _tab_height(rects):
    return max(r["y"] + r["height"] for r in rects.values()) - min(r["y"] for r in rects.values())


def _fit_window(h, box, pane):
    if h.machine:
        return

    def size():
        rects = {p["pane_id"]: p["rect"] for p in h.layout(pane)["panes"]}
        return _tab_width(rects), _tab_height(rects)

    background_view.fit(box, size, (MIN_WIDTH, MIN_HEIGHT))


def _window_hint(h, target, width, height):
    rows = MIN_ROWS * max(sum(split_key(k)[1] == 1 for k in col) for col in target)
    small = width < MIN_WIDTH or height < min(rows, MIN_HEIGHT)
    return f"（{WINDOW_SMALL}）" if small and not h.machine else ""


def _column_ratio(ratio, width):
    left = ratio * width
    return ratio if min(left, width - left) >= MIN_WIDTH / 2 else DEFAULT_RATIO


def _rebalance(h, t):
    lead = t["slots"][LEAD]
    layout = h.layout(lead)
    rects = {p["pane_id"]: p["rect"] for p in layout["panes"]}
    cols = columns_of(rects, t["slots"].values())
    changed = False
    if len(cols) == 2:
        width = _tab_width(rects)
        split = next((s for s in layout["splits"] if s["direction"] == "right"
                      and s["rect"]["width"] == width), None)
        if split:
            ratio = _column_ratio(t.get("ratio", DEFAULT_RATIO), width)
            delta = ratio - split["ratio"]
            if delta and rects[lead]["width"] != round(width * ratio):
                if delta > 0:
                    h.resize(lead, "right", delta)
                else:
                    h.resize(cols[1][0], "left", -delta)
                changed = True
            t["ratio"] = ratio
    for col in cols:
        equalize(h, col, floor=MIN_ROWS)
    return changed


def slot_name(code, n, key):
    role, instance = split_key(key)
    if role == "tester" and instance > 1:
        return herdr_space.agent_name(code, n, "test-writer", instance - 1)
    role = role.replace("reviewer-", "review-").replace("researcher", "research")
    return herdr_space.agent_name(code, n, role, instance)


def pane_labels(h):
    return {p["pane_id"]: p.get("label") for p in h.call("pane", "list", *h._ws()).get("panes", [])
            if not h.workspace or p.get("workspace_id", h.workspace) == h.workspace}


def occupant(name, label):
    return f"{name or '無名稱的 agent'}（pane 標籤：{label or '無'}）"


def label_fits(label, code, n, key, requested=None):
    default = slot_name(code, n, key)
    if label and label in (default, requested):
        return True
    role, instance = split_key(key)
    rounds = instance == 1 and (role == "tester" or role.startswith("reviewer-"))
    return rounds and re.fullmatch(re.escape(default) + r"-r\d+", label or "") is not None


def restore_names(h, t, box, requested=None):
    code = herdr_space.box_code(box)
    n = t["issue"]
    agents = {a["pane_id"]: a.get("name") for a in h.agents(t["tab_id"])}
    labels = pane_labels(h)
    unnamed = [(key, pane) for key, pane in t["slots"].items() if pane in agents and not agents[pane]]
    for key, pane in unnamed:
        if not label_fits(labels.get(pane), code, n, key, (requested or {}).get(key)):
            raise TeamLayoutError(f"i{n} 的 {key} 位 {pane} 已由 {occupant(None, labels.get(pane))} 使用")
    for key, pane in unnamed:
        h.call("agent", "rename", pane, labels[pane])
        record(box, n, f"pane {pane} 的 agent 名稱補回 {labels[pane]}")
        agents[pane] = labels[pane]
    return agents, labels


def repair_labels(h, t, box, requested=None):
    code = herdr_space.box_code(box)
    if not code:
        return False
    n = t["issue"]
    agents, labels = restore_names(h, t, box, requested)
    changed = False
    for key, pane in t["slots"].items():
        name = agents.get(pane) or (requested or {}).get(key) or slot_name(code, n, key)
        if not name.startswith(herdr_space.prefix(code, n)):
            raise TeamLayoutError(f"{pane} 已由 {occupant(name, labels.get(pane))} 使用")
        if any(label == name and other != pane for other, label in labels.items()):
            raise TeamLayoutError(f"{name} @ {h.workspace} 已有同名標籤")
        if labels.get(pane) != name:
            h.call("pane", "rename", pane, name)
            record(box, n, f"pane {pane} 標籤改為 {name}")
            changed = True
    return changed


def rebalance(tab, box, *, workspace=None, machine=None, run=None):
    n = issue_of_label(tab)
    if n is None:
        return False
    t, _ = load_table(box, n)
    if not t or LEAD not in t["slots"] or (not t["column"] and not herdr_space.box_code(box)):
        return False
    h = Herdr(run, machine, workspace)
    tab_id = h.find_tab(n, box)
    if tab_id is None or tab_id != t.get("tab_id"):
        return False
    live = set(h.tab_panes(tab_id))
    if t["slots"][LEAD] not in live:
        return False
    t["column"] = [k for k in t["column"] if t["slots"].get(k) in live]
    t["slots"] = {k: p for k, p in t["slots"].items() if p in live}
    before = t.get("ratio")
    _fit_window(h, box, t["slots"][LEAD])
    renamed = repair_labels(h, t, box)
    changed = _rebalance(h, t) or renamed
    if not changed and t.get("ratio") == before:
        return False
    save_table(box, n, t)
    return True


KEEP = (LEAD, "builder")
BLOCKED = "blocked"


def _finished(t):
    f = t.get("finished")
    return [k for k in f if isinstance(k, str) and k in t["slots"] and k not in KEEP] if isinstance(f, list) else []


def _retire_finished(h, t, box, n, tab_id, names=(), only=None, *, target=None, cap=None, idle_only=False):
    keys = [k for k in _finished(t) if only is None or k in only]
    wanted = set() if herdr_space.box_code(box) else set(names)
    if not keys and not wanted:
        return []
    agents = h.agents(tab_id)
    busy = {a.get("pane_id"): a["agent_status"] for a in agents if a.get("agent_status") in (BLOCKED, "working")}
    if idle_only:
        eligible = {a.get("pane_id") for a in agents if a.get("name") in names} - busy.keys()
        excluded = {k for k in keys if t["slots"][k] not in eligible}
        t["finished"] = [k for k in t["finished"] if k not in excluded]
        keys = [k for k in keys if k not in excluded]
    available = []
    for k in keys:
        pane = t["slots"][k]
        if pane in busy and not (busy[pane] == BLOCKED and k.partition("#")[0] == "tester"):
            record(box, n, f"{k}（pane {pane}）已完成但 agent 狀態為 {busy[pane]}（等待處理），不收")
            continue
        available.append(k)
    if target is not None:
        if "reviewer-final" not in available:
            available = [k for k in available if k in target[1]]
        if any(len(set(col).difference(available)) > cap for col in target):
            return []
    out, closed = [], set()
    for k in available:
        pane = t["slots"][k]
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
        if pane in busy:
            record(box, n, f"已完成的 {a['name']}（pane {pane}）agent 狀態為 {busy[pane]}（等待處理），不收")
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
    tab_id = h.find_tab(n, box)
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
    h, t, n, tab_id = got
    marked = list(t["finished"])
    _retire_finished(h, t, box, n, tab_id)
    save_table(box, n, t)
    return marked


def retire_finished(tab, box, keys, *, names=(), workspace=None, machine=None, run=None, idle_only=False):
    got = _mark(tab, box, keys, workspace, machine, run)
    if not got:
        return []
    h, t, n, tab_id = got
    out = _retire_finished(h, t, box, n, tab_id, names, only=set(keys), idle_only=idle_only)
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
        if role and a.get("pane_id") in live and (a.get("name") or "").startswith(f"i{n}-"):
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
                ratio=DEFAULT_RATIO, warn_panes=DEFAULT_WARN_PANES, run=None, warn=None, agent_name=None):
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
    tab_id = h.find_tab(n, box)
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
                               env=env, research=research, ratio=ratio, warn_panes=warn_panes, run=run, warn=warn, agent_name=agent_name)
        tab_id, root = h.create_tab(f"i{n}", cwd, env)
        t = new_table(n, tab_id, workspace, machine, research, ratio)
        t["slots"][LEAD] = root
        repair_labels(h, t, box)
        save_table(box, n, t)
        return {"pane_id": root, "tab_id": tab_id, "created": True, "warnings": warnings}
    if t is None:
        if herdr_space.box_code(box):
            raise TeamLayoutError("缺少位置表，無法確認分頁")
        if problem:
            warnings.append(problem)
        t = _rebuild(h, n, box, tab_id, research, ratio, problem or "位置表不存在")
    if t.get("tab_id") != tab_id:
        t["tab_id"] = tab_id
    live = set(h.tab_panes(tab_id))
    for k in [k for k, p in t["slots"].items() if p not in live]:
        del t["slots"][k]
    t["column"] = [k for k in t["column"] if k in t["slots"]]
    if LEAD in t["slots"] and _finished(t):
        _retire_finished(h, t, box, n, tab_id)
        save_table(box, n, t)
        live = set(h.tab_panes(tab_id))
    restoring = LEAD not in t["slots"]
    if restoring and (key != LEAD or not live or live != set(t["slots"].values())):
        raise TeamLayoutError(f"i{n} 的 lead 位已消失，無法確認補位位置")
    created = key not in t["slots"]
    order = t["column"].copy()
    if created and not restoring:
        order.insert(plan_insert(order, key), key)
    target = role_columns(order)
    lead = t["slots"].get(LEAD)
    code = herdr_space.box_code(box)
    if code:
        restore_names(h, t, box, {key: agent_name})
    agents = h.agents(tab_id) if key == LEAD and lead else []
    if code and any(
            a.get("pane_id") == lead and a.get("workspace_id") == workspace
            and a.get("name") == f"i{n}-claude-lead" for a in agents):
        replacement = h.split(lead, "down", DEFAULT_RATIO, cwd, env)
        h.close(lead)
        t["slots"][LEAD] = lead = replacement
        save_table(box, n, t)
        created = True
    for agent in agents:
        if agent.get("pane_id") == lead:
            name = agent.get("name") or ""
            if not name.startswith(herdr_space.prefix(code, n)) or role_of_agent(name) != LEAD:
                raise TeamLayoutError(f"i{n} 的 lead 位 {lead} 已由 {occupant(name, pane_labels(h).get(lead))} 使用")
    anchor = lead or next(iter(live))
    if not os.path.exists(table_path(box, n)):
        save_table(box, n, t)
    _fit_window(h, box, anchor)
    rects = {p["pane_id"]: p["rect"] for p in h.layout(anchor)["panes"]}
    if restoring:
        columns = columns_of(rects, live)
        expected = [[t["slots"][k] for k in col if k != LEAD] for col in target]
        if columns != [col for col in expected if col] or (not expected[0] and len(live) > 1):
            raise TeamLayoutError(f"i{n} 無法安全補回左上角 lead，保留原分頁")
    tab_w, tab_h = _tab_width(rects), _tab_height(rects)
    hint = _window_hint(h, target, tab_w, tab_h)
    cap = tab_h // MIN_ROWS
    if not created and order and (tab_w < MIN_WIDTH or any(len(col) > cap for col in target)):
        warnings.append(f"i{n} tab 寬 {tab_w}、高 {tab_h} 行，{key} 既有位置無法調整")
        repair_labels(h, t, box, {key: agent_name})
        save_table(box, n, t)
        return {"pane_id": t["slots"][key], "tab_id": tab_id, "created": False, "warnings": warnings}
    if order and tab_w < MIN_WIDTH:
        _refuse(box, n, f"i{n} tab 寬 {tab_w}，兩欄欄寬不足，至少需要 {MIN_WIDTH} 字；{key} 未建立{hint}")
    if not restoring and len(target[1]) > cap and _finished(t):
        retired = _retire_finished(h, t, box, n, tab_id, target=target, cap=cap)
        save_table(box, n, t)
        if retired:
            return ensure_slot(tab, role, box, instance=instance, workspace=workspace, machine=machine, cwd=cwd,
                               env=env, research=research, ratio=ratio, warn_panes=warn_panes, run=run, warn=warn, agent_name=agent_name)
    if order and any(len(col) > cap for col in target):
        _refuse(box, n, f"i{n} tab 寬 {tab_w}、高 {tab_h} 行，每欄最多 {cap} 個 {MIN_ROWS} 行的 pane；{key} 未建立{hint}")
    reflow(h, t, target, rects, _column_ratio(ratio, tab_w), cwd, env)
    repair_labels(h, t, box, {key: agent_name})
    t["column"] = order
    t["research"] = bool(t.get("research") or research)
    if created and isinstance(t.get("finished"), list):
        t["finished"] = [k for k in t["finished"] if k != key]
    _rebalance(h, t)
    save_table(box, n, t)
    if created and len(order) > warn_panes:
        msg = f"i{n} 已有 {len(order)} 個 worker pane（警示門檻 {warn_panes}）；仍然建立"
        warnings.append(msg)
        record(box, n, msg)
        (warn or (lambda m: print(f"警告：{m}", file=sys.stderr)))(msg)
    return {"pane_id": t["slots"][key], "tab_id": tab_id, "created": created, "warnings": warnings}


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
    code = herdr_space.box_code(box)
    if code and (h.find_tab(n, box) != t["tab_id"] or pane not in h.tab_panes(t["tab_id"])):
        raise TeamLayoutError(f"{pane} 不屬於本工作區")
    t["column"] = [k for k in t["column"] if k != key]
    try:
        h.close(pane)
    except TeamLayoutError:
        pass
    save_table(box, n, t)
    return True


def role_of_agent(name):
    m = re.fullmatch(r"(?:[a-z0-9]{1,5}-i\d+|i\d+-[a-z0-9]+)-(.+?)(?:-r\d+)?", name or "")
    if not m:
        return None
    role = m.group(1).replace("review-", "reviewer-")
    if role == "research":
        return "researcher"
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
