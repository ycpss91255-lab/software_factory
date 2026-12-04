#!/usr/bin/env python3
"""use 預檢（#251）：issue team 啟動前，只讀 <ws>/.herdr-tracks/init.json，init 沒完成就停下並列出缺什麼。

與 preflight.py 分開：這裡不跑任何項目的 check（不看 trust、模板、帳號、遠端），只信任 init 寫下的標記；
標記內容與實際環境是否一致由 init.py（dry-run）與 preflight.py 負責，不在 use 預檢重複。
全程唯讀：不寫標記、不備份損毀標記、不建立任何檔案或資料夾。

fail-closed：讀不到、解析不了、註冊表載入失敗、版本字串無法比較，一律視為未完成。
沒有略過旗標或環境變數；唯一能放行的是標記完整且所有項目 done。
lead_run.py 與 coordinator.py dispatch 啟動時呼叫同一個 gate()，這裡是唯一的判定點。

設定檔（與 lead_run、coordinator 共用同一份 --config）：
  [init]
  outdated = "warn"   # 標記的 skill 版本低於目前 herdr-tracks/VERSION：warn（預設，只警告）或 block（擋下）

結束碼：放行回 None（版本落後的警告印在 stderr）；擋下回 6（USE_BLOCKED_EXIT）；設定檔有誤丟 ValueError，由入口回 1。
用法：python3 -I use_check.py --ws <ws> [--config <設定檔>]    單獨執行時結束碼 0 放行、6 擋下、1 設定檔錯誤。
"""
import argparse
import json
import os
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python3 -I 不含腳本目錄
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))  # 共用程式（#287）

USE_BLOCKED_EXIT = 6
OUTDATED_MODES = ("warn", "block")
DEFAULT_OUTDATED = "warn"


def outdated_mode(cfg):
    """設定檔 [init] outdated：warn（預設）或 block；其他值是設定錯誤（丟 ValueError，呼叫端回結束碼 1）。"""
    sec = (cfg or {}).get("init", {})
    if not isinstance(sec, dict):
        raise ValueError("[init] 必須是表格")
    v = sec.get("outdated", DEFAULT_OUTDATED)
    if v not in OUTDATED_MODES:
        raise ValueError(f"[init] outdated 只能是 {' 或 '.join(OUTDATED_MODES)}：{v!r}")
    return v


def _init_cmd(ws):
    return f"python3 herdr-tracks/init/init.py --ws {ws}"


def _result(ws, blocked, problems, warnings, missing=(), outdated=False):
    return {"ok": not blocked, "ws": ws, "blocked": blocked, "problems": list(problems), "missing": list(missing),
            "warnings": list(warnings), "outdated": outdated,
            "hint": (f"請到 tdd-workflow-init skill 完成設定，不要在 tdd-workflow 內自行修正。先看計畫（唯讀 dry-run）：{_init_cmd(ws)}；請使用者在終端機自行執行 {_init_cmd(ws)} 進入互動模式（逐項詢問，預覽後輸入 y 才寫入）；"
                     "agent 不得代為同意或帶寫入旗標，缺項由使用者逐項回答（#252、#275），不由 agent 代填") if blocked or outdated else ""}


def check(ws, outdated="warn"):
    """唯讀預檢，回傳 {ok, blocked, problems, missing, warnings, outdated, hint}；任何例外都視為擋下。"""
    try:
        return _check(ws, outdated)
    except Exception as e:  # noqa: BLE001  fail-closed：預檢本身出錯不得放行
        return _result(ws, True, [f"預檢無法完成，視為 init 未完成：{type(e).__name__}: {e}"], [])


def _check(ws, outdated):
    import init_contract as contract
    if outdated not in OUTDATED_MODES:
        raise ValueError(f"outdated 只能是 {' 或 '.join(OUTDATED_MODES)}")
    if not isinstance(ws, str) or not os.path.isdir(ws):
        return _result(ws, True, [f"ws 不存在：{ws}"], [])
    m = contract.load_marker(ws)
    if m["status"] == "absent":
        return _result(ws, True, [f"init 標記不存在：{m['path']}。請先執行 init"], [])
    if m["status"] != "ok":
        return _result(ws, True, [f"init 標記損毀（{m['reason']}），視為未完成：{m['path']}"], [])
    problems, missing = [f"標記內項目記錄無效：{p}" for p in m["problems"]], []
    for it in contract.items():
        e = m["items"].get(it.name)
        if e is None:
            missing.append(it.name)
            problems.append(f"項目 {it.name}：標記沒有這一項（尚未 init）")
        elif e["state"] != "done":
            missing.append(it.name)
            problems.append(f"項目 {it.name}：狀態 {e['state']}，不是 done")
        elif e["version"] < it.version:
            missing.append(it.name)
            problems.append(f"項目 {it.name}：標記版本 v{e['version']} 低於目前 v{it.version}，需重跑 init")
    cur = contract.skill_version()
    cmp = contract.compare_versions(m["skill_version"], cur)
    if cmp is None:
        problems.append(f"無法比較版本（標記 {m['skill_version']!r}、目前 {cur!r}），視為未完成")
        return _result(ws, True, problems, [], missing)
    lag = cmp < 0
    warnings = []
    if lag:
        msg = f"標記的 skill 版本 {m['skill_version']} 低於目前 {cur}，請重跑 init"
        if outdated == "block":
            problems.append(msg + "（設定 [init] outdated = \"block\"，擋下）")
        else:
            warnings.append(msg + "（設定 [init] outdated = \"warn\"，僅警告）")
    return _result(ws, bool(problems), problems, warnings, missing, outdated=lag)


def gate(ws, cfg, err=None):
    """啟動入口的唯一呼叫點：回傳 (None, result) 放行或 (結束碼, result) 擋下；警告印到 err（預設 stderr）。
    cfg 是已解析的設定檔 dict；[init] 設定錯誤丟 ValueError，由呼叫端回報為設定錯誤。"""
    res = check(ws, outdated_mode(cfg))
    for w in res["warnings"]:
        print(f"警告：{w}。{res['hint']}", file=err or sys.stderr)
    return (USE_BLOCKED_EXIT if res["blocked"] else None), res


def blocked_payload(res):
    """啟動入口擋下時印在 stdout 的 JSON（各入口共用，格式固定）。"""
    return {"status": "init-incomplete", "error": "init 尚未完成，不啟動 issue team：" + "；".join(res["problems"]),
            "missing": res["missing"], "problems": res["problems"], "hint": res["hint"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description="use 預檢：唯讀檢查 <ws>/.herdr-tracks/init.json（#251）")
    ap.add_argument("--ws", required=True)
    ap.add_argument("--config", help="設定檔（讀 [init] outdated）；沒給用預設 warn")
    a = ap.parse_args(argv)
    cfg = {}
    try:
        if a.config:
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
        rc, res = gate(a.ws, cfg)
    except (OSError, ValueError) as e:       # TOMLDecodeError 是 ValueError
        print(json.dumps({"error": f"設定檔有誤：{e}"}, ensure_ascii=False))
        return 1
    print(json.dumps(blocked_payload(res) if rc else res, ensure_ascii=False))
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
