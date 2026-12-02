#!/usr/bin/env python3
"""在 herdr pane 中確定性地驅動一個 Claude agent：開 pane／啟動 → 交派任務 → 等待 → 依 JSON Schema 驗證結果檔。

重跑安全（idempotent）：以任務內容 hash 記錄狀態在 <box>/<name>.state.json
- 同一個任務已有合法結果 → 直接輸出，不重新交派（避免重複的 GitHub 留言）
- 同一個任務已交派但尚未完成 → 只繼續等待，不重新交派

結束碼：0 = ok（stdout 為 {"status":"ok","result":{...}}）
        3 = blocked（stdout 為 {"status":"blocked","screen":"..."}；處理完畫面後以相同參數重跑即可接續）
        4 = failed（stdout 為 {"status":"failed","error":"..."}）
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

BOX_DEFAULT = "/home/cyc/seggpt_ws/.cache/agents"


def herdr(*args, check=True):
    p = subprocess.run(["herdr", *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"herdr {' '.join(args)} 失敗：{p.stderr.strip() or p.stdout.strip()}")
    if p.returncode != 0:
        return {"error": p.stderr.strip() or p.stdout.strip()}
    out = p.stdout.strip()
    try:
        return json.loads(out) if out else {}
    except json.JSONDecodeError:
        return {"raw": out}


def agent_status(name):
    p = subprocess.run(["herdr", "agent", "get", name], capture_output=True, text=True)
    if p.returncode != 0:
        return None
    return json.loads(p.stdout)["result"]["agent"]["agent_status"]


def screen(name, lines=80):
    p = subprocess.run(["herdr", "agent", "read", name, "--source", "recent-unwrapped", "--lines", str(lines)],
                       capture_output=True, text=True)
    return p.stdout


# ---- 最小 JSON Schema 驗證（type/properties/required/items/enum）----
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def validate(v, s, path="$"):
    errs = []
    t = s.get("type")
    if t == "number" or t == "integer":
        if isinstance(v, bool) or not isinstance(v, (int, float)) or (t == "integer" and not isinstance(v, int)):
            return [f"{path}: 應為 {t}"]
    elif t in _TYPES and not isinstance(v, _TYPES[t]):
        return [f"{path}: 應為 {t}"]
    if "enum" in s and v not in s["enum"]:
        errs.append(f"{path}: 值 {v!r} 不在 {s['enum']}")
    if t == "object":
        for k in s.get("required", []):
            if k not in v:
                errs.append(f"{path}: 缺少欄位 {k}")
        for k, sub in s.get("properties", {}).items():
            if k in v:
                errs += validate(v[k], sub, f"{path}.{k}")
    if t == "array" and "items" in s:
        for i, item in enumerate(v):
            errs += validate(item, s["items"], f"{path}[{i}]")
    return errs


def pick_pane(tab_anchor):
    """在 anchor 所在 tab 找面積最大的 pane，回傳 (pane_id, direction)。"""
    lay = herdr("pane", "layout", "--pane", tab_anchor)["result"]["layout"]
    best = max(lay["panes"], key=lambda p: p["rect"]["width"] * p["rect"]["height"])
    r = best["rect"]
    # 終端字元約高寬比 2:1，寬度 > 2.2 倍高度才往右切
    return best["pane_id"], ("right" if r["width"] > 2.2 * r["height"] else "down")


def tab_pane(workspace, label, cwd):
    """找出標籤為 label 的 tab（herdr 會在標籤前加圖示，所以比對結尾）；沒有就建立。
    回傳 (pane_id, direction)；新建 tab 時直接用它的根 pane（direction 為 None）。"""
    tabs = herdr("tab", "list", "--workspace", workspace)["result"]["tabs"]
    for t in tabs:
        if t["label"].split(" ")[-1] == label:
            panes = [p for p in herdr("pane", "list", "--workspace", workspace)["result"]["panes"]
                     if p["tab_id"] == t["tab_id"]]
            return pick_pane(panes[0]["pane_id"])
    r = herdr("tab", "create", "--workspace", workspace, "--cwd", cwd, "--label", label, "--no-focus")["result"]
    return r["root_pane"]["pane_id"], None


def ensure_agent(a):
    if agent_status(a.name) is not None:
        return
    if a.use_pane:
        pane = a.use_pane
    elif a.tab:
        target, direction = tab_pane(a.workspace, a.tab, a.cwd)
        pane = target if direction is None else herdr(
            "pane", "split", "--pane", target, "--direction", direction,
            "--cwd", a.cwd, "--no-focus")["result"]["pane"]["pane_id"]
    else:
        target, direction = pick_pane(a.split_in)
        pane = herdr("pane", "split", "--pane", target, "--direction", direction,
                     "--cwd", a.cwd, "--no-focus")["result"]["pane"]["pane_id"]
    herdr("pane", "run", pane,
          f"export GH_TOKEN=$(gh auth token --user {a.gh_user}) GH_PROMPT_DISABLED=1; cd {a.cwd}")
    time.sleep(3)
    herdr("agent", "start", a.name, "--kind", "claude", "--pane", pane, "--timeout", "120000",
          "--", "--permission-mode", "auto", "-n", a.name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--task-file", required=True)
    ap.add_argument("--schema-file", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--use-pane", help="直接使用這個空 shell pane")
    g.add_argument("--split-in", help="在這個 pane 所在的 tab 切出新 pane")
    g.add_argument("--tab", help="放進標籤為此值的 tab（不存在就建立），例如 i35")
    ap.add_argument("--workspace", default=os.environ.get("HERDR_WORKSPACE_ID", "w4"))
    ap.add_argument("--gh-user", default="ycpss91255-agent")
    ap.add_argument("--cwd", default="/home/cyc/seggpt_ws")
    ap.add_argument("--box", default=BOX_DEFAULT)
    ap.add_argument("--timeout-s", type=int, default=6 * 3600)
    ap.add_argument("--max-fixes", type=int, default=3)
    a = ap.parse_args()

    os.makedirs(a.box, exist_ok=True)
    task = open(a.task_file, encoding="utf-8").read()
    schema = json.load(open(a.schema_file, encoding="utf-8"))
    h = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
    result_path = os.path.join(a.box, f"{a.name}.{h}.result.json")
    state_path = os.path.join(a.box, f"{a.name}.state.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}

    def emit(obj, code):
        print(json.dumps(obj, ensure_ascii=False))
        sys.exit(code)

    def check_result():
        if not os.path.exists(result_path):
            return None, "結果檔不存在"
        try:
            data = json.load(open(result_path, encoding="utf-8"))
        except json.JSONDecodeError as e:
            return None, f"不是合法 JSON：{e}"
        errs = validate(data, schema)
        return (data, None) if not errs else (None, "；".join(errs))

    # 已完成 → 直接回傳
    data, _ = check_result()
    if state.get("hash") == h and state.get("phase") == "done" and data is not None:
        emit({"status": "ok", "result": data, "cached": True}, 0)

    ensure_agent(a)

    def submit(extra=""):
        msg = (f"請完整閱讀並執行 {a.task_file}。完成後把結果以 JSON 寫到 {result_path}，"
               f"必須符合 JSON Schema {a.schema_file}。{extra}最後只回覆 DONE。")
        # --wait 會先確認 agent 開始動作，避免剛送出時仍是 idle 被誤判為「完成但沒結果」
        r = herdr("agent", "prompt", a.name, msg, "--wait", "--timeout", "600000", check=False)
        if "agent_prompt_stalled" in json.dumps(r):
            emit({"status": "failed", "error": "交派後 agent 沒有開始動作", "screen": screen(a.name)}, 4)

    if state.get("hash") != h:  # 新任務才交派
        if os.path.exists(result_path):
            os.remove(result_path)
        submit()
        state = {"hash": h, "phase": "submitted", "fixes": 0}
        json.dump(state, open(state_path, "w"))

    deadline = time.time() + a.timeout_s
    while time.time() < deadline:
        time.sleep(2)
        st = herdr("agent", "wait", a.name, "--timeout", "600000", check=False)
        status = (st.get("result") or {}).get("agent", {}).get("agent_status") or agent_status(a.name)
        if status == "blocked":
            emit({"status": "blocked", "screen": screen(a.name)}, 3)
        if status in ("idle", "done"):
            data, err = check_result()
            if data is not None:
                state["phase"] = "done"
                json.dump(state, open(state_path, "w"))
                emit({"status": "ok", "result": data, "cached": False}, 0)
            if state["fixes"] >= a.max_fixes:
                emit({"status": "failed", "error": f"結果檔仍不合格：{err}", "screen": screen(a.name)}, 4)
            state["fixes"] += 1
            json.dump(state, open(state_path, "w"))
            submit(f"（上一次結果不合格：{err}。請修正後重寫結果檔。）")
        if status is None:
            emit({"status": "failed", "error": "agent 已不存在"}, 4)
    emit({"status": "failed", "error": "逾時"}, 4)


if __name__ == "__main__":
    main()
