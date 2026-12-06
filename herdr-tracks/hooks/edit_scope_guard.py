#!/usr/bin/env python3
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "use"))
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
import approvals  # noqa: E402
import policy  # noqa: E402
import uncovered  # noqa: E402

EDIT_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}


def block(why):
    print("已擋下：" + why, file=sys.stderr)
    return 2


def parse_args(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True, choices=policy.ROLES)
    for k in ("worktree", "box", "ws", "agent"):
        ap.add_argument(f"--{k}", required=True)
    ap.add_argument("--policy")
    return ap.parse_args(argv)


def decide(a, data):
    if not isinstance(data, dict):
        return block("hook 輸入格式不符（硬規則 hook 為 fail-closed，#428）")
    key = EDIT_TOOLS.get(data.get("tool_name"))
    if key is None:
        return 0
    inp = data.get("tool_input")
    path = inp.get(key) if isinstance(inp, dict) else None
    if not isinstance(path, str) or not path:
        return block(f"{data.get('tool_name')} 沒有可判定的寫入路徑（硬規則 hook 為 fail-closed，#428）")
    ctx = {"worktree": a.worktree, "box": a.box, "ws": a.ws, "agent": a.agent,
           "result_hash": uncovered.round_hash(a.box, a.agent)}
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else a.worktree
    verdict, why, _, _ = approvals._classify_edit(policy.load(a.policy), a.role, [path], ctx, cwd)
    if verdict != "approve":
        return block(why)
    return 0


def main(argv=None):
    a = parse_args(argv)
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return block("hook 收到無法解析的輸入（硬規則 hook 為 fail-closed，#428）")
    return decide(a, data)


if __name__ == "__main__":
    sys.exit(main())
