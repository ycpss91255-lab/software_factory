import json
import re

PHASES = ("research", "build", "test", "review", "fix", "report", "cleanup")
STATUSES = ("ok", "blocked", "failed")
ROLES = ("admin", "supervisor", "builder", "tester", "reviewer", "researcher")
PROPOSERS = ("builder", "tester", "reviewer", "researcher")
NO_DECISIONS = ("builder、tester、reviewer、researcher 沒有決定權，decisions 一律填 []；"
                "測試說明改寫在摘要或留言內文，需要別人決定的事改寫在 blockers")
KEYS = ("phase", "role", "issue", "pr", "head_sha", "status", "decisions", "blockers", "next", "task_hash")

JSON_BLOCK = re.compile(r"```json\s*\n(.*?)\n\s*```", re.S)
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_AGENT_NAME = re.compile(r"\b(claude|codex|agy|antigravity|gemini|gpt|chatgpt|copilot|anthropic|openai)\b", re.I)
_TEXT_KEYS = ("next", "task_hash")


def render(prose, block):
    return f"{prose.rstrip()}\n\n```json\n{json.dumps(block, ensure_ascii=False, indent=2)}\n```\n"


def skeleton(phase, role, issue, pr, head_sha, task_hash):
    if not task_hash or not isinstance(task_hash, str):
        raise ValueError("交接骨架缺 task_hash")
    block = {"phase": phase, "role": role, "issue": issue, "pr": pr, "head_sha": head_sha or "", "status": "ok",
             "decisions": [], "blockers": [], "next": "", "task_hash": task_hash}
    return f"```json\n{json.dumps({k: block[k] for k in KEYS}, ensure_ascii=False, indent=2)}\n```"


def parse(body):
    found = JSON_BLOCK.findall(body or "")
    if not found:
        return None
    try:
        data = json.loads(found[-1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def is_final(block):
    return isinstance(block, dict) and block.get("phase") == "report" and block.get("status") == "ok"


def blocks(body):
    return JSON_BLOCK.findall(body or "")


def before_block(body, raw):
    start = None
    for match in JSON_BLOCK.finditer(body):
        if match.group(1) == raw:
            start = match.start()
    return body[:start] if start is not None else ""


def check_raw(raw):
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        return [f"不是合法 JSON（{e.msg}）"]
    return validate(data)


def latest_per_author_role(items):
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
    if not isinstance(block, dict):
        return ["區塊必須是 JSON 物件"]
    errs = [f"缺少欄位 {k}" for k in KEYS if k not in block]
    escalation = (block.get("phase"), block.get("role"), block.get("status")) == ("report", "supervisor", "blocked")
    allowed = KEYS + ("cause",) if escalation else KEYS
    errs += [f"未知欄位 {k}" for k in block if k not in allowed]
    if escalation and block.get("cause", "other") not in ("review_cap", "sync_cap", "other"):
        errs.append("cause 不合法")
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


def decision_errors(block):
    if isinstance(block, dict) and block.get("role") in PROPOSERS and block.get("decisions"):
        return [NO_DECISIONS]
    return []


def check_comment(body):
    block = parse(body)
    if block is None:
        return ["缺少機器可讀的 JSON 區塊"]
    errs = validate(block) + decision_errors(block)
    prose = JSON_BLOCK.sub("", body or "").strip()
    if not prose:
        errs.append("缺少人看的敘述")
    return errs


def _valid_blocks(comments):
    for c in comments:
        b = parse(c)
        if b is not None and not validate(b):
            yield b


def latest(comments):
    last = None
    for b in _valid_blocks(comments):
        last = b
    return last


def is_duplicate(comments, block):
    return any(b["phase"] == block["phase"] and b["task_hash"] == block["task_hash"] and b["status"] == "ok"
               for b in _valid_blocks(comments))


def resume(comments):
    last = latest(comments)
    if last is None:
        return {"action": "start", "block": None}
    return {"action": "continue" if last["status"] == "ok" else "stop", "block": last}
