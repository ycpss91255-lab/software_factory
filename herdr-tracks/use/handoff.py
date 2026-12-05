"""階段交接留言（#122）：固定格式、機器可讀區塊、驗證與中斷續跑。

交接驗證只有這一套（#316）：lead、decisions、cleanup 與 gates/pr_gates.py 都呼叫本檔，不另行定義欄位或列舉。

留言 = 人看的完整敘述 + 結尾一段 fenced JSON。鍵名與列舉值是協定的一部分，固定用英文。
區塊只寫角色、issue、PR、SHA 與狀態；不寫 agent 名稱與版本（#24；名稱與版本只放 #74 證據檔）。
"""
import json
import re

PHASES = ("research", "build", "test", "review", "fix", "report", "cleanup")
STATUSES = ("ok", "blocked", "failed")
ROLES = ("admin", "supervisor", "builder", "tester", "reviewer", "researcher")
KEYS = ("phase", "role", "issue", "pr", "head_sha", "status", "decisions", "blockers", "next", "task_hash")

_BLOCK = re.compile(r"```json\s*\n(.*?)\n\s*```", re.S)
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
# agent 名稱與模型名（不分大小寫、整字比對）
_AGENT_NAME = re.compile(r"\b(claude|codex|agy|antigravity|gemini|gpt|chatgpt|copilot|anthropic|openai)\b", re.I)
_TEXT_KEYS = ("next", "task_hash")


def render(prose, block):
    """人看的敘述 + 機器可讀區塊。"""
    return f"{prose.rstrip()}\n\n```json\n{json.dumps(block, ensure_ascii=False, indent=2)}\n```\n"


def skeleton(phase, role, issue, pr, head_sha, task_hash):
    """任務文字附的交接區塊骨架（#364）：欄位恰為 KEYS，task_hash 填本任務的實際值；缺 task_hash 拒絕產生。"""
    if not task_hash or not isinstance(task_hash, str):
        raise ValueError("交接骨架缺 task_hash")
    block = {"phase": phase, "role": role, "issue": issue, "pr": pr, "head_sha": head_sha or "", "status": "ok",
             "decisions": [], "blockers": [], "next": "", "task_hash": task_hash}
    return f"```json\n{json.dumps({k: block[k] for k in KEYS}, ensure_ascii=False, indent=2)}\n```"


def parse(body):
    """取留言中最後一個 JSON 區塊；沒有或不是合法 JSON 回傳 None。"""
    found = _BLOCK.findall(body or "")
    if not found:
        return None
    try:
        data = json.loads(found[-1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def is_final(block):
    """最終交接留言（lead 收尾時貼的 phase=report、status=ok 區塊）；lead_run 的續跑判斷與 forge_state 共用這個定義（#371）。"""
    return isinstance(block, dict) and block.get("phase") == "report" and block.get("status") == "ok"


def blocks(body):
    """留言中所有 JSON 區塊的原文（由前到後）；PR gate 逐一驗證用（#316）。"""
    return _BLOCK.findall(body or "")


def check_raw(raw):
    """單一區塊原文的錯誤清單：不是合法 JSON 或不合格都回報；空清單表示合格。"""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        return [f"不是合法 JSON（{e.msg}）"]
    return validate(data)


def latest_per_author_role(items):
    """items：依時間由舊到新的 (作者, 區塊原文)。留言不能編輯（#224），所以同一作者、同一角色只留最新一個（#316）。
    角色取自區塊的 role；無法解析出角色的區塊以 (作者, None) 為鍵，會被同一作者之後的任何區塊取代。
    回傳 [(作者, 區塊原文)]，依各鍵最新區塊的出現順序。"""
    latest = {}
    for author, raw in items:
        who = (author or "").strip().lower()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        role = data.get("role") if isinstance(data, dict) and isinstance(data.get("role"), str) else None
        latest.pop((who, None), None)
        latest.pop((who, role), None)
        latest[(who, role)] = (author, raw)
    return list(latest.values())


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def validate(block):
    """回傳錯誤清單；空清單表示合格。"""
    if not isinstance(block, dict):
        return ["區塊必須是 JSON 物件"]
    errs = [f"缺少欄位 {k}" for k in KEYS if k not in block]
    errs += [f"未知欄位 {k}" for k in block if k not in KEYS]
    if errs:
        return errs
    if block["phase"] not in PHASES:
        errs.append(f"phase 不合法：{block['phase']!r}（可用：{', '.join(PHASES)}）")
    if block["role"] not in ROLES:
        errs.append(f"role 不合法：{block['role']!r}（可用：{', '.join(ROLES)}）")
    if block["status"] not in STATUSES:
        errs.append(f"status 不合法：{block['status']!r}（可用：{', '.join(STATUSES)}）")
    if not isinstance(block["issue"], int) or isinstance(block["issue"], bool):
        errs.append("issue 必須是整數")
    if block["pr"] is not None and (not isinstance(block["pr"], int) or isinstance(block["pr"], bool)):
        errs.append("pr 必須是整數或 null")
    if block["head_sha"] and not _SHA.match(str(block["head_sha"])):
        errs.append("head_sha 必須是 7 到 40 位的十六進位字串（或空字串）")
    for k in ("decisions", "blockers"):
        if not isinstance(block[k], list):
            errs.append(f"{k} 必須是陣列")
    for k in ("next", "task_hash"):
        if not isinstance(block[k], str):
            errs.append(f"{k} 必須是字串")
    for k in ("decisions", "blockers", "next"):
        for s in _strings(block[k]):
            m = _AGENT_NAME.search(s)
            if m:
                errs.append(f"{k} 含 agent 或模型名稱 {m.group(0)!r}；只寫角色（#24、#74）")
                break
    return errs


def check_comment(body):
    """整則留言檢查：要有敘述、要有合格區塊。"""
    block = parse(body)
    if block is None:
        return ["缺少機器可讀的 JSON 區塊"]
    errs = validate(block)
    prose = _BLOCK.sub("", body or "").strip()
    if not prose:
        errs.append("缺少人看的敘述")
    return errs


def _valid_blocks(comments):
    for c in comments:
        b = parse(c)
        if b is not None and not validate(b):
            yield b


def latest(comments):
    """最後一則合格交接留言的區塊；沒有回傳 None。comments 依時間由舊到新。"""
    last = None
    for b in _valid_blocks(comments):
        last = b
    return last


def is_duplicate(comments, block):
    """同一階段、同一 task_hash 已經成功交接過就不重貼。"""
    return any(b["phase"] == block["phase"] and b["task_hash"] == block["task_hash"] and b["status"] == "ok"
               for b in _valid_blocks(comments))


def resume(comments):
    """流程中斷後從哪裡接：
    start（沒有交接留言）、continue（最後狀態 ok，從 block['phase'] 的下一階段接）、stop（blocked 或 failed）。"""
    last = latest(comments)
    if last is None:
        return {"action": "start", "block": None}
    return {"action": "continue" if last["status"] == "ok" else "stop", "block": last}
