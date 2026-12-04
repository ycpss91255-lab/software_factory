#!/usr/bin/env python3
"""issue team 版面腳本（#271）：一個 issue 開啟的所有 herdr agent 放在同一個 `i<n>` tab，版面固定、只由本檔建立。

版面：左側 lead 佔滿高度；右側由上到下依角色槽位固定排列：
  researcher（研究類才有）、builder、tester、reviewer-spec、reviewer-standards。
同角色的額外實例（key 為 `<角色>#<序號>`，例如第二個 tester）往下追加在最底，不重排既有 pane。
右側不限數量；pane 數超過警示門檻（預設 8）只印警告，仍然建立，單一 pane 高度不做下限檢查。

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
結束碼：0 成功（stdout 為 JSON）；1 錯誤（非 i<n> tab、不合法角色、lead 位消失等）。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

LEAD = "lead"
RIGHT_ROLES = ("researcher", "builder", "tester", "reviewer-spec", "reviewer-standards")
ROLES = (LEAD,) + RIGHT_ROLES
DEFAULT_RATIO = 0.5
DEFAULT_WARN_PANES = 8
VERSION = 1


class TeamLayoutError(Exception):
    pass


# ---- 純函式 ----
def issue_of_label(label):
    """tab 標籤 → issue 編號；不是 `i<n>`（含圖示前綴的情況）就回傳 None。"""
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
    """右側欄（由上到下的 key 清單）中新 key 應插入的索引。
    額外實例（序號 > 1）一律追加在最底；基本角色插在所有排名較前的基本角色之後、額外實例之前。"""
    if split_key(key)[1] > 1:
        return len(column)
    idx = 0
    for i, k in enumerate(column):
        if split_key(k)[1] == 1 and rank(k) < rank(key):
            idx = i + 1
    return idx


def border_targets(y0, height, k):
    """k 個 pane 均分高度時，各 pane 之間 k-1 條邊界的 y 座標。"""
    return [y0 + round((j + 1) * height / k) for j in range(k - 1)]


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
    """回傳 (表, 問題)：檔案不存在 → (None, None)；損毀或結構不合 → (None, 原因)。"""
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
    """整組關閉（#233）時刪除位置表與記錄檔；回傳是否刪了東西。"""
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


# ---- herdr 呼叫層 ----
def subprocess_run(argv):
    p = subprocess.run(["herdr", *argv], capture_output=True, text=True, encoding="utf-8", errors="replace")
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


def equalize(h, panes, max_steps=None):
    """把右側欄各 pane 的高度調成大致相同（herdr 的 resize 是移動邊界；遇到巢狀切法就多跑幾輪）。"""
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
            if abs(d) <= 1:
                continue
            sp = next((s for s in lay.get("splits", []) if s.get("direction") == "down" and s["rect"]["x"] == r["x"]
                       and s["rect"]["y"] <= border <= s["rect"]["y"] + s["rect"]["height"]
                       and abs(s["rect"]["y"] + round(s["ratio"] * s["rect"]["height"]) - border) <= 1), None)
            if not sp:
                continue
            amt = abs(d) / sp["rect"]["height"]
            if d > 0:
                h.resize(col[j], "down", amt)
            else:
                h.resize(col[j + 1], "up", amt)
            moved = True
            break
        if not moved:
            return


# ---- 核心 ----
def _rebuild(h, n, box, tab_id, research, ratio, reason):
    """位置表不存在或損毀：以 herdr 現況重建（agent 名稱 `i<n>-<cli>-<role>` 對到角色；lead 退回最左上的 pane）。"""
    t = new_table(n, tab_id, h.workspace, h.machine, research, ratio)
    live = set(h.tab_panes(tab_id))
    found = {}
    for a in h.agents(tab_id):
        m = re.fullmatch(rf"i{n}-[a-z0-9]+-(.+)", a.get("name") or "")
        if m and a.get("pane_id") in live:
            role = m.group(1).replace("review-", "reviewer-")
            if role in ROLES:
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
    """回傳該角色固定位置的 pane：{"pane_id","tab_id","created","warnings"}。冪等；不存在就依規則切出（不搶焦點）。"""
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
        t = None   # tab 已不存在：舊表作廢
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
    for k in [k for k, p in t["slots"].items() if p not in live]:   # 已消失的 pane：丟掉對應，稍後依順序補回
        del t["slots"][k]
    t["column"] = [k for k in t["column"] if k in t["slots"]]
    if key in t["slots"]:
        save_table(box, n, t)
        return {"pane_id": t["slots"][key], "tab_id": tab_id, "created": False, "warnings": warnings}
    if LEAD not in t["slots"]:
        raise TeamLayoutError(f"i{n} 的 lead 位已消失，不自動重建（lead 是版面的根）；請人工處理")
    column = t["column"]
    idx = plan_insert(column, key)
    if not column:
        new = h.split(t["slots"][LEAD], "right", ratio, cwd, env)
        t["ratio"] = ratio
    elif idx == 0:   # 補在最上面：先切在最上方 pane 之下，再與它互換位置（herdr 只能向右、向下切）
        top = t["slots"][column[0]]
        new = h.split(top, "down", 0.5, cwd, env)
        h.swap(new, top)
    else:
        new = h.split(t["slots"][column[idx - 1]], "down", 0.5, cwd, env)
    column.insert(idx, key)
    t["slots"][key] = new
    t["research"] = bool(t.get("research") or research)
    save_table(box, n, t)
    equalize(h, [t["slots"][k] for k in column])
    if len(column) > warn_panes:
        msg = f"i{n} 右側已有 {len(column)} 個 pane（警示門檻 {warn_panes}）；仍然建立"
        warnings.append(msg)
        record(box, n, msg)
        (warn or (lambda m: print(f"警告：{m}", file=sys.stderr)))(msg)
    return {"pane_id": new, "tab_id": tab_id, "created": True, "warnings": warnings}


def retire_slot(tab, role, box, *, instance=1, workspace=None, machine=None, run=None):
    """重啟前關掉舊的：關閉該位置的 pane 並從位置表移除；之後 ensure_slot 會依順序補在原位。回傳是否關了 pane。"""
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
        pass   # pane 已經不在
    save_table(box, n, t)
    return True


def role_of_agent(name):
    """`i<n>-<cli>-<role>` → 版面角色（lead_run 的 review-<axis> 對到 reviewer-<axis>）；對不到回傳 None。"""
    m = re.fullmatch(r"i\d+-[a-z0-9]+-(.+)", name or "")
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
