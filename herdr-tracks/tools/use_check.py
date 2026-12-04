#!/usr/bin/env python3
"""use 預檢（#251）：issue team 啟動前，只讀 <ws>/.herdr-tracks/init.json，init 沒完成就停下並列出缺什麼。

與 preflight.py 分開：這裡不跑任何項目的 check（不看 trust、模板、帳號、遠端），只信任 init 寫下的標記；
標記內容與實際環境是否一致由 init.py（dry-run）與 preflight.py 負責，不在 use 預檢重複。
全程唯讀：不寫標記、不備份損毀標記、不建立任何檔案或資料夾。
fail-closed：讀不到、解析不了、註冊表載入失敗，一律視為未完成。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python3 -I 不含腳本目錄
    sys.path.insert(0, HERE)


def _init_cmd(ws):
    return f"python3 herdr-tracks/tools/init.py --ws {ws}"


def _result(ws, blocked, problems, missing=()):
    return {"ok": not blocked, "ws": ws, "blocked": blocked, "problems": list(problems), "missing": list(missing),
            "hint": (f"先看計畫：{_init_cmd(ws)}；確認後寫入：{_init_cmd(ws)} --apply --yes；"
                     "缺項由使用者逐項回答（#252），不由 agent 代填") if blocked else ""}


def check(ws):
    """唯讀預檢，回傳 {ok, blocked, problems, missing, hint}；任何例外都視為擋下。"""
    try:
        return _check(ws)
    except Exception as e:  # noqa: BLE001  fail-closed：預檢本身出錯不得放行
        return _result(ws, True, [f"預檢無法完成，視為 init 未完成：{type(e).__name__}: {e}"])


def _check(ws):
    import init
    if not isinstance(ws, str) or not os.path.isdir(ws):
        return _result(ws, True, [f"ws 不存在：{ws}"])
    m = init.load_marker(ws)
    if m["status"] == "absent":
        return _result(ws, True, [f"init 標記不存在：{m['path']}。請先執行 init"])
    if m["status"] != "ok":
        return _result(ws, True, [f"init 標記損毀（{m['reason']}），視為未完成：{m['path']}"])
    problems, missing = [f"標記內項目記錄無效：{p}" for p in m["problems"]], []
    for it in init.items():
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
    return _result(ws, bool(problems), problems, missing)
