import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import json
import mmap
import multiprocessing
import os
from pathlib import Path
import re
from statistics import median
import sys


ROLES = {"builder", "tester", "test-writer", "reviewer", "reviewer-spec",
         "reviewer-standards", "reviewer-final", "researcher", "lead", "coordinator"}
TASK = re.compile(r"(?:^|[/\\\s])(?:[\w.-]+-)?i([0-9]{1,12})-([\w-]+?)(?:-r\d+)?\.task\.md\b")


def role_name(value):
    name = re.sub(r"^(claude|codex|agy)-", "", str(value).replace("_", "-"))
    name = name.replace("review-", "reviewer-")
    return name if name in ROLES else "未歸類"


CWD = re.compile(rb'"(?:c|\\u0063)(?:w|\\u0077)(?:d|\\u0064)"\s*:\s*("[^"\\\n]*(?:\\.[^"\\\n]*)*")')
CODEX_FIELDS = (b'"cwd"', b'"total_token_usage"', b'.task.md', b'"session_meta"', b'\\u',
                b'"output_text"', b'"reasoning"', b'_call"')
CLAUDE_FIELDS = (b'"cwd"', b'"usage"', b'"custom-title"', b'"sessionId"', b'.task.md', b'\\u')


def contains_workspace(stream, ws):
    if not os.fstat(stream.fileno()).st_size:
        return False
    with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data.find(str(ws).encode()) >= 0:
            return True
        for match in CWD.finditer(data):
            raw = match[1]
            if os.name != "nt" and b"\\" not in raw and b"/." not in raw and b"//" not in raw:
                continue
            try:
                directory = json.loads(raw)
            except ValueError:
                continue
            if Path(os.path.normpath(directory)).is_relative_to(ws):
                return True
    return False


def records(path, ws=None, codex=False):
    fields = CODEX_FIELDS if codex else CLAUDE_FIELDS
    with path.open("rb") as stream:
        if ws is not None and not contains_workspace(stream, ws):
            return
        for line in stream:
            if ws is not None and not any(field in line for field in fields):
                continue
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):
                continue
            if isinstance(row, dict):
                yield row


def obj(value):
    return value if isinstance(value, dict) else {}


def timestamp(value):
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def task(content):
    if isinstance(content, list):
        for block in content:
            if obj(block).get("type") in ("text", "input_text"):
                found = task(block.get("text"))
                if found:
                    return found
    if isinstance(content, str):
        match = TASK.search(content)
        if match:
            return int(match[1]), role_name(match[2])


def counts(data, codex):
    cached = "cached_input_tokens" if codex else "cache_read_input_tokens"
    values = (data.get("input_tokens"), data.get(cached, 0),
              data.get("output_tokens"), data.get("cache_creation_input_tokens", 0))
    if any(type(n) is not int or n < 0 for n in values):
        return
    inputs, reads, outputs, writes = values
    if codex and inputs < reads:
        return
    return (inputs - reads if codex else inputs + writes, reads, outputs)


def size(value):
    if not value:
        return 0
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return len(text.encode("utf-8", "surrogatepass"))


def output_sizes(blocks):
    if isinstance(blocks, str):
        blocks = [dict(type="text", text=blocks)]
    sizes = {}
    for block in blocks if isinstance(blocks, list) else []:
        block = obj(block)
        name = str(block.get("type"))
        if name in ("text", "output_text"):
            entry = ("chat", size(block.get("text")))
        elif name in ("thinking", "reasoning"):
            entry = ("thinking", size(block.get("thinking") or block.get("summary")))
        elif name.endswith(("_call", "tool_use")):
            body = block.get("arguments") or block.get("input") or block.get("action")
            entry = ("tools", size(block.get("name")) + size(body))
        else:
            continue
        sizes[hash(json.dumps(block, sort_keys=True))] = entry
    return sizes


def chat_tokens(sizes, output, thinking):
    totals = dict(chat=0, thinking=0, tools=0)
    for name, amount in sizes.values():
        totals[name] += amount
    if type(thinking) is int and thinking >= 0:
        output = max(0, output - thinking)
        totals["thinking"] = 0
    written = sum(totals.values())
    return output * totals["chat"] / written if written else 0


def read_session(path, ws, kind):
    codex = kind == "codex"
    sid = cwd = inferred = named = None
    first_workspace_cwd = None
    previous = (0, 0, 0)
    reasoned = 0
    pending = {}
    messages = defaultdict(dict)
    calls = []
    for row in records(path, ws, codex):
        event = row.get("type")
        if not codex and event == "custom-title":
            title = row.get("customTitle")
            if isinstance(title, str):
                if re.fullmatch(r"(?:[\w-]+-)?coordinator", title):
                    named = (None, "coordinator")
                else:
                    named = task(title + ".task.md")
        payload = obj(row.get("payload"))
        message = obj(row.get("message"))
        meta = payload if codex else row
        if not sid:
            if codex and event != "session_meta":
                continue
            ident = meta.get("id" if codex else "sessionId")
            if not isinstance(ident, str) or not ident:
                continue
            sid = (kind, ident)
        directory = meta.get("cwd")
        if isinstance(directory, str) and directory:
            cwd = Path(os.path.normpath(directory))
            if first_workspace_cwd is None and cwd.is_relative_to(ws):
                first_workspace_cwd = cwd
        if codex:
            if (not inferred and event == "response_item" and payload.get("type") == "message"
                    and payload.get("role") == "user"):
                inferred = task(payload.get("content"))
            if event == "response_item":
                if payload.get("type") != "message":
                    pending.update(output_sizes([payload]))
                elif payload.get("role") == "assistant":
                    pending.update(output_sizes(payload.get("content")))
            if event != "event_msg":
                continue
            if not inferred and payload.get("type") == "user_message":
                inferred = task(payload.get("message"))
            if payload.get("type") != "token_count":
                continue
            data = obj(obj(payload.get("info")).get("total_token_usage"))
        else:
            if not inferred and event == "user":
                inferred = task(message.get("content"))
            if event != "assistant":
                continue
            mid = message.get("id")
            if not isinstance(mid, str) or not mid:
                continue
            messages[mid].update(output_sizes(message.get("content")))
            data = obj(message.get("usage"))
        value = counts(data, codex)
        if not value:
            continue
        try:
            when = timestamp(row.get("timestamp"))
        except (ValueError, OverflowError):
            continue
        if codex:
            delta = tuple(n - old for n, old in zip(value, previous))
            if min(delta) < 0 or not any(delta):
                continue
            previous = value
            key = (sid, value)
            sizes, pending = pending, {}
            total = data.get("reasoning_output_tokens")
            thinking = total - reasoned if type(total) is int else None
            reasoned = total if type(total) is int else reasoned
        else:
            key = (kind, mid)
            delta = value
            sizes = messages[mid]
            thinking = obj(data.get("output_tokens_details")).get("thinking_tokens")
        if cwd is None or not cwd.is_relative_to(ws):
            continue
        calls.append((key, when, delta, sizes, thinking))
    if not calls:
        return
    calls = [(key, when, (*delta, chat_tokens(sizes, delta[2], thinking)))
             for key, when, delta, sizes, thinking in calls]
    if named == (None, "coordinator"):
        inferred = named
    inferred = inferred or named
    parts = first_workspace_cwd.relative_to(ws).parts
    if not inferred and len(parts) >= 2 and parts[0] == "worktree" and parts[1].isdecimal():
        inferred = (int(parts[1]), "未歸類")
    return sid, inferred or (None, "未歸類"), calls


def sessions(files, ws):
    if len(files) < 2 or sum(size for path, kind, size in files) < 256 * 1024 ** 2:
        for path, kind, size in files:
            yield read_session(path, ws, kind)
        return
    with ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 1),
                             mp_context=multiprocessing.get_context("spawn")) as pool:
        pending = {path: pool.submit(read_session, path, ws, kind)
                   for path, kind, size in sorted(files, key=lambda item: -item[2])}
        for path, kind, size in files:
            yield pending.pop(path).result()


def summarize(calls):
    if not calls:
        return {"status": "沒有資料"}
    openings = {}
    fresh = cached = output = chat = 0
    for sid, when, a, b, c, d in calls:
        if sid not in openings or when < openings[sid][0]:
            openings[sid] = (when, a + b)
        fresh += a
        cached += b
        output += c
        chat += d
    return dict(sessions=len(openings), calls=len(calls), uncached_input=fresh,
                cached_input=cached, output=output, tokens=fresh + cached + output,
                chat_output=round(chat), other_output=output - round(chat),
                chat_share=100 * chat / output if output else 0,
                avg_input=(fresh + cached) / len(calls),
                avg_opening_input=sum(size for _, size in openings.values()) / len(openings))


def report(ws, issue, since=None, until=None):
    ws = Path(ws).resolve()
    assignments = {}
    groups = defaultdict(list)
    mapping = ws / ".box/usage-sessions.jsonl"
    if mapping.exists():
        for row in records(mapping):
            kind, sid, number = row.get("kind"), row.get("session_id"), row.get("issue")
            role = role_name(row.get("role"))
            if kind not in ("claude", "codex", "agy") or not isinstance(sid, str):
                continue
            if role != "coordinator" and type(number) is not int:
                continue
            assignments[kind, sid] = (number, role)
            if kind == "agy":
                groups[number, role] = []
    roots = {"claude": Path(os.getenv("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "projects",
             "codex": Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "sessions"}
    seen = set()
    coordinator = []
    files = []
    for kind, root in roots.items():
        if not root.exists():
            continue
        if not root.is_dir():
            raise NotADirectoryError
        for path in root.rglob("*.jsonl"):
            stat = path.stat()
            if since is not None and stat.st_mtime < since.timestamp():
                continue
            files.append((path, kind, stat.st_size))
    for result in sessions(files, ws):
        if not result:
            continue
        sid, inferred, calls = result
        number, role = assignments.get(sid) or inferred
        for key, when, delta in calls:
            if key in seen:
                continue
            seen.add(key)
            if (since is None or when >= since) and (until is None or when < until):
                target = coordinator if role == "coordinator" else groups[number, role]
                target.append((sid, when, *delta))
    common = dict(coordinator=summarize(coordinator),
                  unassigned=summarize(groups.get((None, "未歸類"), [])))
    if issue is None:
        totals = defaultdict(int)
        for (number, role), calls in groups.items():
            if number is not None and calls:
                totals[number] += summarize(calls)["tokens"]
        return dict(common, median_tokens=median(totals.values()) if totals else None)
    selected = {role: calls for (number, role), calls in groups.items() if number == issue}
    return dict(common, roles={role: summarize(calls) for role, calls in selected.items()},
                total=summarize([call for calls in selected.values() for call in calls]))


def table(data):
    lines = ["## Token 用量", "|角色|Session|呼叫|非快取輸入|讀快取|輸出|對話占比（%）|平均輸入|平均開場|總量|",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    rows = {**data["roles"], "issue 合計": data["total"], "coordinator（另計）": data["coordinator"],
            "未歸類（無 issue，另計）": data["unassigned"]}
    for role, row in rows.items():
        if "status" in row:
            lines.append(f"|{role}|沒有資料|" + "—|" * 8)
        else:
            lines.append(f"|{role}|" + "|".join(str(round(row[key], 2)) for key in
                         ("sessions", "calls", "uncached_input", "cached_input", "output",
                          "chat_share", "avg_input", "avg_opening_input", "tokens")) + "|")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ws", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--issue", type=int)
    mode.add_argument("--median", action="store_true")
    parser.add_argument("--since", type=timestamp)
    parser.add_argument("--until", type=timestamp)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        data = report(args.ws, args.issue, args.since, args.until)
    except (OSError, ValueError):
        print("警告：無法讀取用量紀錄", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(data, ensure_ascii=False))
    elif args.median:
        print("issue 總量中位數", data["median_tokens"] if data["median_tokens"] is not None else "沒有資料")
    else:
        print(table(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
