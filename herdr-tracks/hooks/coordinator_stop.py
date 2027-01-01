#!/usr/bin/env python3
import hashlib
import json
import os
import re
import sys
import time
import tomllib
from pathlib import Path

USE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "use")
COORD = os.path.abspath(os.path.join(USE, "coordinator.py"))


def _session_name(event):
    if "session_name" in event:
        return event["session_name"]
    if not event.get("session_id") or not event.get("transcript_path"):
        return None
    name = None
    with open(event["transcript_path"], encoding="utf-8") as transcript:
        for line in transcript:
            if '"custom-title"' not in line and '"agent-name"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("sessionId") != event["session_id"]:
                continue
            if row.get("type") == "custom-title":
                name = row.get("customTitle")
            elif row.get("type") == "agent-name":
                name = row.get("agentName")
    return name


def _recorded(block, repo):
    if not repo or block.get("is_error"):
        return False
    content = block.get("content", "")
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    url = rf"https://github\.com/{re.escape(repo)}/(?:issues|pull)/[0-9]+(?:#issuecomment-[0-9]+)?(?![\w/#-])"
    return isinstance(content, str) and re.search(url, content, re.IGNORECASE) is not None


def _skip_reason(text):
    return re.search(r"(?m)^\s*不需記錄[：:][ \t]*\S", text)


def _first_reminder(state, session, uuid):
    if not uuid:
        return True
    key = hashlib.sha256(json.dumps([session, uuid]).encode()).hexdigest()
    directory = Path(state).with_suffix(".reminders")
    try:
        directory.mkdir(exist_ok=True)
        try:
            (directory / key).touch(exist_ok=False)
        except FileExistsError:
            return False
    except OSError as exc:
        print(f"coordinator_stop：無法保存提醒紀錄（{type(exc).__name__}）", file=sys.stderr)
    return True


def _valid_block(block):
    if not isinstance(block, dict) or not isinstance(block.get("type"), str):
        return False
    if block["type"] == "text":
        return isinstance(block.get("text"), str)
    if block["type"] == "tool_use":
        data = block.get("input", {})
        return (isinstance(block.get("id", ""), str) and isinstance(data, dict)
                and isinstance(data.get("command", ""), str))
    if block["type"] == "tool_result":
        content = block.get("content")
        if isinstance(content, list) and any(
                isinstance(item, dict) and not isinstance(item.get("text", ""), str)
                for item in content):
            return False
        return isinstance(block.get("tool_use_id"), str)
    return True


def _discussion(event, repo, state):
    import report
    if not event.get("session_id") or not event.get("transcript_path"):
        return ""
    if _skip_reason(event.get("last_assistant_message") or ""):
        return ""
    missing = []
    pending = set()
    answered = False
    with open(event["transcript_path"], encoding="utf-8") as transcript:
        for line in transcript:
            try:
                row = json.loads(line)
            except ValueError:
                print("coordinator_stop：略過無效的 JSON 列", file=sys.stderr)
                continue
            if not isinstance(row, dict) or row.get("sessionId") != event["session_id"]:
                continue
            if row.get("isMeta") or row.get("isSidechain"):
                continue
            role = row.get("type")
            if role not in ("assistant", "user"):
                continue
            message = row.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
            if not isinstance(blocks, list) or not all(map(_valid_block, blocks)):
                print("coordinator_stop：略過格式不符的訊息列", file=sys.stderr)
                continue
            if role == "assistant":
                kinds = {b["type"] for b in blocks}
                if "tool_use" in kinds or "text" in kinds:
                    answered = "tool_use" not in kinds
            for block in blocks:
                kind = block.get("type")
                if role == "assistant":
                    if kind == "text":
                        if _skip_reason(block["text"]):
                            missing.clear()
                    elif kind == "tool_use" and block.get("name") == "Bash" and block.get("id"):
                        command = block.get("input", {}).get("command", "")
                        if any(s in command for s in ("gh issue comment", "gh issue create", "coordinator.py decide")):
                            pending.add(block["id"])
                    continue
                if kind == "tool_result" and block.get("tool_use_id") in pending:
                    pending.remove(block["tool_use_id"])
                    if _recorded(block, repo):
                        missing.clear()
                if kind != "text":
                    continue
                text = block["text"].strip()
                if not text:
                    continue
                if "origin" in row:
                    origin = row["origin"]
                    if not isinstance(origin, dict) or origin.get("kind") != "human":
                        continue
                elif (row.get("isCompactSummary") or report.parse_session_message(text)
                      or text.startswith(("<system-reminder", "<task-notification", "<teammate-message",
                                          "[Request interrupted by user"))):
                    continue
                if answered:
                    missing.clear()
                    pending.clear()
                    answered = False
                if re.fullmatch(
                        r"(?:早安|午安|晚安|你好|您好|謝謝|感謝|收到|好的?|了解|沒問題|確認|OK|"
                        r"(?:請(?:問|回報|查詢)?)?(?:目前|現在)?(?:#\d+的?)?(?:目前|現在)?進度(?:如何|到哪了)?)"
                        r"[？?。！!]*", re.sub(r"\s+", "", text), re.IGNORECASE):
                    continue
                label = "決定" if re.search(r"決定|採用|就用|確定要|改成", text) else "要求"
                missing.append((row.get("uuid"), label))
    missing = [label for uuid, label in missing if _first_reminder(state, event["session_id"], uuid)]
    if not missing:
        return ""
    return "本輪尚未寫入 issue 的項目：" + "、".join(missing) + "。請記錄到相關 issue，或註明「不需記錄：理由」。"


def _default_plan(state, name, event, reasons):
    if not name:
        return {}
    sys.path.insert(0, os.path.abspath(USE))
    import coordinator
    import expand
    import roles
    queue = expand.load_queue(state)
    options = queue["options"]
    if not options.get("config"):
        return {}
    config = Path(options["config"]).read_text(encoding="utf-8")
    settings = tomllib.loads(config)
    if name != roles.coordinator_session(settings, options.get("ws")):
        return {}
    try:
        reminder = _discussion(event, settings.get("forge", {}).get("repo"), state)
        if reminder:
            reasons.append(reminder)
    except Exception as exc:  # noqa: BLE001
        print(f"coordinator_stop：討論檢查失敗（{type(exc).__name__}）", file=sys.stderr)
    if os.environ.get("HERDR_TRACKS_ROLE") != "dispatcher":
        return {}
    key = hashlib.sha256(json.dumps([queue, config], sort_keys=True).encode()).hexdigest()
    cache = Path(state).with_suffix(".stop.json")
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved["key"] == key and 0 <= time.time() - saved["time"] < 60:
            if saved.get("ready"):
                import resources
                if resources.dispatch_pids_low(settings, options.get("machine")):
                    return {}
            return saved
    except (OSError, ValueError, KeyError, TypeError):
        pass
    plan, current = coordinator.expand_plan(state)
    if current == queue:
        saved = {"key": key, "time": time.time(), "ready": [r[0] for r in plan["ready"]]}
        try:
            cache.write_text(json.dumps(saved), encoding="utf-8")
        except OSError:
            pass
    return plan


def _state_arg(argv):
    for i, x in enumerate(argv):
        if x == "--state" and i + 1 < len(argv):
            return argv[i + 1]
        if x.startswith("--state="):
            return x.split("=", 1)[1]
    return None


def decide(stdin_text, argv, plan=None):
    try:
        event = json.loads(stdin_text)
        active = event.get("stop_hook_active") is True
    except (ValueError, AttributeError):
        event = {}
        active = False
    if active:
        return 0, "", "coordinator_stop：stop_hook_active 為 true（已提示過 expand），放行\n"
    state = _state_arg(argv)
    if not state:
        return 0, "", "coordinator_stop：沒有給 --state，放行\n"
    reasons = []
    err = ""
    try:
        p = _default_plan(state, _session_name(event), event, reasons) if plan is None else plan(state)
    except Exception as e:  # noqa: BLE001
        p = {}
        err = f"coordinator_stop：無法計算可展開的 issue（{type(e).__name__}），請手動執行 expand --state {state}\n"
    ready = [r[0] if isinstance(r, (list, tuple)) else r for r in p.get("ready") or []]
    if ready:
        nums = " ".join(f"#{n}" for n in ready)
        reasons.append(f"仍有可展開的 issue（{nums}）且資源足夠，不要停下等待（以 token 換時間）。"
                       f"先執行 python3 -I {COORD} expand --state {state} 把它們全部派出。")
    if not reasons:
        return 0, "", err
    return 0, json.dumps({"decision": "block", "reason": "\n".join(reasons)}, ensure_ascii=False), err


def main():
    code, out, err = decide(sys.stdin.read(), sys.argv[1:])
    if out:
        print(out)
    if err:
        sys.stderr.write(err)
    return code


if __name__ == "__main__":
    sys.exit(main())
