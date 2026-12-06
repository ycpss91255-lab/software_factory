#!/usr/bin/env python3
import json
import os
import sys

USE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "use")
COORD = os.path.abspath(os.path.join(USE, "coordinator.py"))


def _default_plan(state):
    sys.path.insert(0, os.path.abspath(USE))
    import coordinator
    return coordinator.expand_plan(state)[0]


def _state_arg(argv):
    for i, x in enumerate(argv):
        if x == "--state" and i + 1 < len(argv):
            return argv[i + 1]
        if x.startswith("--state="):
            return x.split("=", 1)[1]
    return None


def decide(stdin_text, argv, plan=None):
    try:
        active = json.loads(stdin_text).get("stop_hook_active") is True
    except (ValueError, AttributeError):
        active = False
    if active:
        return 0, "", "coordinator_stop：stop_hook_active 為 true（已提示過 expand），放行\n"
    state = _state_arg(argv)
    if not state:
        return 0, "", "coordinator_stop：沒有給 --state，放行\n"
    try:
        p = (plan or _default_plan)(state)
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
