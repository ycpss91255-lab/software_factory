#!/usr/bin/env python3
import hashlib
import json
import os
import re
import shlex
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


def _writes_issue(command, repo, config, cwd):
    command = re.sub(r"^GH_TOKEN=\$\(gh auth token --user [\w.-]+\)\s+", "", command.strip())
    if any(c in command for c in ";&|\n`$"):
        return False
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    if any(a.split("=", 1)[0] in ("--help", "-h", "--version", "--dry-run") for a in args):
        return False
    if args[:3] in (["gh", "issue", "comment"], ["gh", "issue", "create"]):
        if any(a.split("=", 1)[0] in ("--web", "-w", "--delete-last", "--edit-last") for a in args):
            return False
        if not any(a in ("--body-file", "--body", "-F", "-b") and args[i + 1].strip()
                   for i, a in enumerate(args[:-1])) and not any(
                       re.fullmatch(r"--body(?:-file)?=.+", a) for a in args):
            return False
        targets = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-R", "--repo")]
        targets.extend(a[7:] for a in args if a.startswith("--repo="))
        return bool(repo) and targets == [repo] and not any("://" in a for a in args)
    if (len(args) < 4 or args[:2] != ["python3", "-I"] or Path(args[2]).name != "coordinator.py"
            or args[3] != "decide" or "--issue" not in args or "--pr" in args
            or "--config" not in args[:-1]):
        return False
    return (Path(cwd) / args[args.index("--config") + 1]).resolve() == Path(config).resolve()


def _skip_reason(text):
    return re.search(r"(?m)^\s*不需記錄[：:][ \t]*\S", text)


def _discussion(event, repo, config):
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
                continue
            if not isinstance(row, dict) or row.get("sessionId") != event["session_id"]:
                continue
            if row.get("isMeta") or row.get("isSidechain"):
                continue
            role = row.get("type")
            if role not in ("assistant", "user"):
                continue
            content = row.get("message", {}).get("content", [])
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
            if role == "assistant":
                kinds = {b.get("type") for b in blocks or [] if isinstance(b, dict)}
                if "tool_use" in kinds or "text" in kinds:
                    answered = "tool_use" not in kinds
            for block in blocks or []:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if role == "assistant":
                    if kind == "text":
                        if _skip_reason(block["text"]):
                            missing.clear()
                    elif kind == "tool_use" and block.get("name") == "Bash" and block.get("id"):
                        command = block.get("input", {}).get("command", "")
                        if _writes_issue(command, repo, config, event.get("cwd") or "."):
                            pending.add(block["id"])
                    continue
                if kind == "tool_result" and block.get("tool_use_id") in pending:
                    pending.remove(block["tool_use_id"])
                    if not block.get("is_error"):
                        missing.clear()
                if kind != "text":
                    continue
                text = block["text"].strip()
                if (not text or text.startswith(("<system-reminder", "<task-notification", "<teammate-message"))
                        or report.parse_session_message(text)):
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
                if re.search(r"決定|採用|就用|確定要|改成", text):
                    missing.append("決定")
                else:
                    missing.append("要求")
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
    reminder = _discussion(event, settings.get("forge", {}).get("repo"), options["config"])
    if reminder:
        reasons.append(reminder)
    key = hashlib.sha256(json.dumps([queue, config], sort_keys=True).encode()).hexdigest()
    cache = Path(state).with_suffix(".stop.json")
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved["key"] == key and 0 <= time.time() - saved["time"] < 60:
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
