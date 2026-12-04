#!/usr/bin/env python3
"""引導式設定（#252）：固定腳本檢查、缺少就詢問使用者、agent 不猜值。

題目註冊介面：項目以 init.Item(questions=(guided.Question(...), ...)) 宣告題目（建議用 guided.question_item 建立項目）。
  Question.id        題目 id（小寫英數、-、_；全註冊表唯一）
  Question.key       目的設定鍵（答案存成 <ws>/.herdr-tracks/settings/<key>.json；全註冊表唯一）
  Question.prompt    問題文字；Question.help 說明（每題都會顯示）
  Question.validate  驗證函式：validate(原始字串) -> 正規化後的值；格式錯誤丟 ValueError（訊息會顯示並重問）
  Question.default   預設值（可選；必須通過 validate）。只在 TTY 逐題詢問、使用者按 Enter 接受時才採用；無 TTY 與 agent 路徑一律不套用。
                     可以是字串，或「default(ws) -> 字串或 None」的函式（#242：預設值由唯讀查詢計算）；函式只在詢問與列出待回答清單時才呼叫，
                     註冊與 import 時不呼叫；丟例外、回 None 或沒通過 validate 都視為沒有預設值
"""
import argparse
import dataclasses
import json
import os
import re
import sys
from typing import Callable, Optional, Union

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))  # 共用程式（#287）
if __name__ == "__main__":             # 當腳本執行時，讓 init 與 init_items 的 `import guided` 拿到同一份模組
    sys.modules.setdefault("guided", sys.modules[__name__])
import init  # noqa: E402

ID_RX = re.compile(r"^[a-z][a-z0-9_-]*$")
KEY_RX = re.compile(r"^[a-z][a-z0-9_-]*$")

AGENT_ENV = "HERDR_TRACKS_AGENT"
EXIT_PENDING = 3       # 還有待回答的問題（無 TTY 只列清單，或問答後仍有跳過）
EXIT_REFUSED = 2


class NotInteractive(init.InitError):
    pass


class AgentRefused(init.InitError):
    pass


@dataclasses.dataclass
class Question:
    id: str
    key: str
    prompt: str
    help: str
    validate: Callable
    default: Optional[Union[str, Callable]] = None
    explicit_consent: bool = False    # 高風險同意（#290）：true 時不接受 Enter、不套任何預設值，只接受親手輸入；註冊時不得帶預設值


def _text(v):
    return isinstance(v, str) and bool(v.strip())


def validate_questions(questions, existing=()):
    """註冊時驗證題目宣告；任何不合格（含與 existing 重複的 id、key）一律丟 InitError。"""
    seen_id = {q.id for q in existing}
    seen_key = {q.key for q in existing}
    for q in questions:
        if not isinstance(q.id, str) or not ID_RX.match(q.id):
            raise init.InitError(f"題目 id 需為小寫英數、-、_ 且以字母開頭：{q.id!r}")
        if not isinstance(q.key, str) or not KEY_RX.match(q.key):
            raise init.InitError(f"題目 {q.id} 的設定鍵需為小寫英數、-、_ 且以字母開頭（不可含路徑）：{q.key!r}")
        if not _text(q.prompt) or not _text(q.help):
            raise init.InitError(f"題目 {q.id} 需要問題文字（prompt）與說明（help）")
        if not callable(q.validate):
            raise init.InitError(f"題目 {q.id} 需要可呼叫的驗證函式（validate）")
        if q.id in seen_id or q.key in seen_key:
            raise init.InitError(f"題目 {q.id}（鍵 {q.key}）與已註冊的題目 id 或設定鍵重複")
        seen_id.add(q.id)
        seen_key.add(q.key)
        if q.explicit_consent and q.default is not None:
            raise init.InitError(f"題目 {q.id} 是高風險同意（explicit_consent），不可有預設值")
        if q.default is not None and not callable(q.default):
            try:
                q.validate(q.default)
            except ValueError as e:
                raise init.InitError(f"題目 {q.id} 的預設值不合格：{e}") from e
            if not _text(q.default):
                raise init.InitError(f"題目 {q.id} 的預設值不可為空")


SETTINGS_DIR = "settings"


def default_for(q, ws):
    """題目此刻的預設值（字串或 None）：函式型預設在這裡才呼叫；丟例外、非字串、沒通過 validate 一律當作沒有預設，不猜。"""
    if q.explicit_consent:      # 高風險同意不接受預設（#290），即使宣告時被塞了預設也一律忽略
        return None
    d = q.default
    if callable(d):
        try:
            d = d(ws)
        except Exception:  # noqa: BLE001  預設值只是提示，查詢失敗不能擋住問答
            return None
    if not isinstance(d, str) or not _text(d):
        return None
    try:
        q.validate(d)
    except ValueError:
        return None
    return d


def settings_path(ws, key):
    """答案的唯一位置：<ws>/.herdr-tracks/settings/<key>.json（不進 repo 歷史）。"""
    if not isinstance(key, str) or not KEY_RX.match(key):
        raise init.InitError(f"設定鍵不合格：{key!r}")
    return os.path.join(ws, ".herdr-tracks", SETTINGS_DIR, key + ".json")


def _load(ws, q):
    """回傳 (狀態, 值或原因)：absent／ok／bad。"""
    path = settings_path(ws, q.key)
    if not os.path.exists(path):
        return "absent", None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get("key") != q.key or not isinstance(d.get("value"), str):
            raise ValueError("內容不是 {key, value} 物件")
        return "ok", q.validate(d["value"])
    except (OSError, ValueError) as e:
        return "bad", f"{path} 無法使用：{e}"


def status(ctx, questions):
    """固定腳本的設定檢查：每題對應的答案檔都存在且通過驗證才算 done；壞檔判 conflict（不覆蓋，由使用者處理）。"""
    missing, bad = [], []
    for q in questions:
        st, info = _load(ctx.ws, q)
        if st == "absent":
            missing.append(q.key)
        elif st == "bad":
            bad.append(info)
    if bad:
        return init.Status("conflict", "；".join(bad))
    if missing:
        return init.Status("missing", "缺少設定：" + "、".join(missing))
    return init.Status("done", "設定已齊全：" + "、".join(q.key for q in questions))


def write_answers(ctx, pairs):
    """寫入使用者的答案（唯一入口）：先驗同意，全部答案先驗證且確認目標不存在，才逐一以 ctx.write_text 寫入（不覆蓋）。"""
    init.require_consent(ctx.consent)
    todo = []
    for q, raw in pairs:
        value = q.validate(raw)
        path = settings_path(ctx.ws, q.key)
        if os.path.exists(path):
            raise init.InitError(f"{path} 已存在，不覆蓋（冪等：只補缺少的）")
        todo.append((q, path, value))
    for q, path, value in todo:
        init.ensure_outside_git(path)
    for q, path, value in todo:
        ctx.write_text(path, json.dumps({"key": q.key, "value": value}, ensure_ascii=False, indent=2) + "\n")
    return [p for _, p, _ in todo]


def question_item(name, version, questions, question):
    """建立帶題目的 init 項目；check 看 <ws>/.herdr-tracks/settings/ 是否已有答案，apply 永遠拒絕（答案只來自使用者）。"""
    qs = tuple(questions)
    return init.Item(name, version, lambda ctx: status(ctx, qs), question, _no_apply, questions=qs)


def _no_apply(ctx):
    raise init.InitError("引導式項目只能由使用者在 TTY 回答，init 不代寫")


def _pending(ws, home, items):
    """固定腳本找出待回答的題目：[(項目, 題目)]。只含 check 為 missing 的項目裡尚無答案檔的題目。"""
    ctx = init.Context(ws, home or os.path.expanduser("~"))
    out = []
    for it in items:
        if not it.questions or init.evaluate(it, ctx).state != "missing":
            continue
        out += [(it, q) for q in it.questions if _load(ws, q)[0] == "absent"]
    return out


SKIP = "/skip"
SKIPPED = object()     # _ask_one 的回傳：使用者跳過或輸入結束（EOF）


def _ask_one(q, inp, out, default=None):
    """問一題直到拿到通過驗證的答案；驗證失敗只顯示原因並重問（不寫入）。回傳值，或 SKIPPED。"""
    out.write(f"\n{q.prompt}\n  說明：{q.help}\n")
    if q.explicit_consent:
        default = None
        out.write("  必須親手輸入，Enter 不算同意\n")
    if default is not None:
        out.write(f"  預設：{default}（按 Enter 採用）\n")
    out.write(f"  輸入 {SKIP} 跳過（該項維持缺少）\n")
    while True:
        out.write("  > ")
        out.flush()
        line = inp.readline()
        if line == "":
            return SKIPPED
        line = line.strip()
        if line == SKIP:
            return SKIPPED
        if line == "" and default is not None:
            line = default
        try:
            return q.validate(line)
        except ValueError as e:
            out.write(f"  格式不符：{e}。請重新輸入，或輸入 {SKIP} 跳過\n")


def is_agent(env=None):
    """HERDR_TRACKS_AGENT 設為非空且不是 0／false 就是 agent 環境（#252；init 互動模式與旗標拒絕共用）。"""
    environ = os.environ if env is None else env
    return environ.get(AGENT_ENV, "").strip().lower() not in ("", "0", "false")


def session(ws, inp, out, home=None, items=None, only=None, env=None):
    """TTY 引導式問答：逐題詢問、預覽寫入內容與位置、經同意才寫入。回傳 {answered, skipped, written}。"""
    if is_agent(env):
        raise AgentRefused(f"拒絕互動答題：偵測到 {AGENT_ENV}（agent 環境）。原因：設定值只能由使用者本人輸入，agent 不得代答、不得套預設。"
                           "修正範例：把待回答的問題轉述給使用者（不帶 TTY 執行會列出清單），請使用者自己在終端機執行 " + answer_command(ws))
    if not (hasattr(inp, "isatty") and inp.isatty()):
        raise NotInteractive("拒絕詢問：輸入不是 TTY。原因：答案只能由使用者在終端機（TTY）輸入，管線、檔案與 agent 無法代答。"
                             "修正範例：請使用者在終端機自行執行 " + answer_command(ws))
    ws = os.path.abspath(ws)
    home = home or os.path.expanduser("~")
    answers, skipped = [], []
    for it, q in _pending(ws, home, init.items() if items is None else items):
        value = _ask_one(q, inp, out, default_for(q, ws))
        if value is SKIPPED:
            skipped.append(q.id)
        else:
            answers.append((q, value))
    res = {"answered": [q.id for q, _ in answers], "skipped": skipped, "written": []}
    if not answers:
        return res
    out.write("\n將寫入：\n")
    for q, v in answers:
        out.write(f"  {settings_path(ws, q.key)}  ←  {v}\n")
    out.write("同意寫入嗎？[y/N] ")
    out.flush()
    ok = inp.readline().strip().lower() in ("y", "yes")
    if ok:
        res["written"] = write_answers(init.Context(ws, home, True), answers)
    return res



def pending_list(ws, home=None, items=None):
    """待回答的題目清單（給無 TTY 時輸出）：預設值只是提示，不會被當成答案。"""
    ws = os.path.abspath(ws)
    its = init.items() if items is None else items
    return [{"item": it.name, "id": q.id, "key": q.key, "prompt": q.prompt, "help": q.help, "default": default_for(q, ws),
             "path": settings_path(ws, q.key)} for it, q in _pending(ws, home, its)]


def answer_command(ws):
    return f"python3 -I herdr-tracks/init/guided.py --ws {ws}"


def render_pending(ws, rows, command=None):
    if not rows:
        return "沒有待回答的問題：設定都已齊全。"
    lines = [f"待回答的問題（{len(rows)} 題）。這裡沒有 TTY，不猜值、不套預設，也沒有寫入任何東西。"]
    for r in rows:
        lines.append(f"- [{r['item']}] {r['id']}：{r['prompt']}")
        lines.append(f"    說明：{r['help']}")
        if r["default"] is not None:
            lines.append(f"    預設（僅供參考，不會自動採用）：{r['default']}")
        lines.append(f"    答案將存放：{r['path']}")
    lines.append(f"請使用者自行在終端機（TTY）執行並回答：{command or answer_command(ws)}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="引導式設定：固定腳本檢查，缺少就在 TTY 逐題詢問使用者；無 TTY 只輸出待回答清單。"
                                 "沒有任何旗標可以帶入答案或預設值。")
    ap.add_argument("--ws", required=True, help="<name>_ws 工作區根")
    ap.add_argument("--home", default=os.path.expanduser("~"), help="agent 設定所在的家目錄（檢查項目用）")
    ap.add_argument("--only", action="append", help="只處理這個項目（可重複）")
    ap.add_argument("--config", help="herdr-tracks 設定檔；有些題目的建議預設值要唯讀查詢 repo，帳號取自 [forge.accounts]（沒給就不查、不給預設）")
    ap.add_argument("--json", action="store_true", help="無 TTY 時以 JSON 輸出待回答清單")
    a = ap.parse_args(argv)
    if a.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(a.config)
    try:
        ws = os.path.abspath(a.ws)
        if not os.path.isdir(ws):
            raise init.InitError(f"ws 不存在：{ws}")
        init.ensure_outside_git(ws)
        items = init.items()
        if a.only:
            unknown = [n for n in a.only if n not in {i.name for i in items}]
            if unknown:
                raise init.InitError("找不到項目：" + "、".join(unknown))
            items = [i for i in items if i.name in a.only]
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            rows = pending_list(ws, a.home, items)
            code = EXIT_PENDING if rows else 0
            if a.json:
                print(json.dumps({"ws": ws, "pending": rows, "exit_code": code, "answer_with": answer_command(ws)},
                                 ensure_ascii=False))
            else:
                print(render_pending(ws, rows))
            return code
        res = session(ws, sys.stdin, sys.stdout, home=a.home, items=items)
    except init.InitError as e:
        print(f"guided：{e}", file=sys.stderr)
        return EXIT_REFUSED
    print(f"已寫入 {len(res['written'])} 個設定；跳過 {len(res['skipped'])} 題。")
    return EXIT_PENDING if res["skipped"] or (res["answered"] and not res["written"]) else 0


if __name__ == "__main__":
    sys.exit(main())
