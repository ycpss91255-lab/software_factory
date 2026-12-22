#!/usr/bin/env python3
import hashlib
import json
import os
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


def _default_plan(state, name):
    if not name or not os.path.isfile(state):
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
    if name != roles.coordinator_session(tomllib.loads(config), options.get("ws")):
        return {}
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
    try:
        name = _session_name(event)
        if plan is None:
            p = _default_plan(state, name)
        elif name and name != "coordinator" and not name.endswith("-coordinator"):
            return 0, "", ""
        else:
            p = plan(state)
    except Exception as e:  # noqa: BLE001
        return 0, "", f"coordinator_stop：無法計算可展開的 issue（{type(e).__name__}），放行；請手動執行 expand --state {state}\n"
    ready = [r[0] if isinstance(r, (list, tuple)) else r for r in p.get("ready") or []]
    if not ready:
        return 0, "", ""
    nums = " ".join(f"#{n}" for n in ready)
    reason = (f"仍有可展開的 issue（{nums}）且資源足夠，不要停下等待（以 token 換時間）。"
              f"先執行 python3 -I {COORD} expand --state {state} 把它們全部派出。")
    return 0, json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False), ""


def main():
    code, out, err = decide(sys.stdin.read(), sys.argv[1:])
    if out:
        print(out)
    if err:
        sys.stderr.write(err)
    return code


if __name__ == "__main__":
    sys.exit(main())
