#!/usr/bin/env python3
import argparse
import contextlib
import io
import json
import os
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
READONLY_ROLES = ("tester", "reviewer", "researcher")
EDIT_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
AGY_FLAG = "--agy"
AGY_TOOLS = ("write_file", "edit_file")
AGY_KEY = "Path"
GUARD_ENV = "HERDR_TRACKS_EDIT_GUARD"
SCRIPT = os.path.basename(__file__)
AGY_FAIL = "已擋下：edit scope guard 無法判定這個 agy 工具呼叫（{why}；agy 的 guard 為 fail-closed，#637）"


def block(why):
    print("已擋下：" + why, file=sys.stderr)
    return 2


def parse_args(argv):
    ap = argparse.ArgumentParser()
    for k in ("role", "worktree", "box", "ws", "agent"):
        ap.add_argument(f"--{k}", required=True)
    ap.add_argument("--policy")
    ap.add_argument("--repo")
    return ap.parse_args(argv)


def _modules():
    sys.path.insert(0, os.path.join(HERE, "..", "use"))
    sys.path.insert(0, os.path.join(HERE, "..", "shared"))
    import approvals
    import policy
    import uncovered
    return approvals, policy, uncovered


def _ctx(a, uncovered):
    ctx = {"worktree": a.worktree, "box": a.box, "ws": a.ws, "agent": a.agent,
           "result_hash": uncovered.round_hash(a.box, a.agent)}
    if a.repo:
        ctx["repo"] = a.repo
    return ctx


def shell(a, data):
    inp = data.get("tool_input")
    cmd = inp.get("command") if isinstance(inp, dict) else None
    if not isinstance(cmd, str) or not cmd.strip():
        return block("Bash 沒有可判定的指令（硬規則 hook 為 fail-closed，#433）")
    cwd = data.get("cwd") or a.worktree
    if not isinstance(cwd, str):
        return block("hook 輸入的 cwd 不是字串，無法解析寫入路徑（硬規則 hook 為 fail-closed，#433）")
    approvals, policy, uncovered = _modules()
    if a.role == "builder":
        verdict, why = policy.decide_command(policy.load(a.policy), "builder", cmd, _ctx(a, uncovered), cwd)
        return block(why) if verdict == "deny" else 0
    if a.role in READONLY_ROLES:
        action, why = approvals.decide(policy.load(a.policy), a.role, {"type": "command", "command": cmd},
                                       _ctx(a, uncovered), cwd)
        return 0 if action == "approve" else block(why or f"角色 {a.role} 的指令未獲放行（#609）")
    ctx = _ctx(a, uncovered)
    why = (policy.remote_test_denial(cmd, ctx, cwd)
           or approvals.test_writer_shell(policy.load(a.policy), cmd, ctx, cwd))
    return block(why) if why else 0


def _is_worktree_test(policy, worktree, path):
    from path_rules import configured_paths, is_test_path
    root, real = policy._real(worktree), policy._real(path)
    return policy._under(real, root) and is_test_path(os.path.relpath(real, root).replace(os.sep, "/"), configured_paths())


def decide(a, data):
    if not isinstance(data, dict):
        return block("hook 輸入格式不符（硬規則 hook 為 fail-closed，#428）")
    if data.get("tool_name") == "Bash" and a.role in ("test_writer", "builder") + READONLY_ROLES:
        return shell(a, data)
    key = EDIT_TOOLS.get(data.get("tool_name"))
    if key is None:
        return 0
    inp = data.get("tool_input")
    path = inp.get(key) if isinstance(inp, dict) else None
    if not isinstance(path, str) or not path:
        return block(f"{data.get('tool_name')} 沒有可判定的寫入路徑（硬規則 hook 為 fail-closed，#428）")
    cwd = data.get("cwd") or a.worktree
    if not isinstance(cwd, str):
        return block("hook 輸入的 cwd 不是字串，無法解析寫入路徑（硬規則 hook 為 fail-closed，#428）")
    approvals, policy, uncovered = _modules()
    if a.role not in policy.ROLES:
        return block(f"未知角色 {a.role!r}（硬規則 hook 為 fail-closed，#428）")
    verdict, why, _, _ = approvals._classify_edit(policy.load(a.policy), a.role, [path], _ctx(a, uncovered), cwd)
    if verdict != "approve":
        return block(why)
    if a.role == "builder" and _is_worktree_test(policy, a.worktree, os.path.join(cwd, os.path.expanduser(path))):
        return block(f"builder 不可修改測試檔（#1151）：{path[:80]}；測試有誤或需要新測試時回報 tests_wrong，由寫測試的 tester 處理")
    return 0


def agy_deny(reason):
    print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False))
    return 0


def agy_guard_args(value):
    tokens = shlex.split(value)
    at = [i for i, t in enumerate(tokens) if os.path.basename(t) == SCRIPT]
    if not at:
        raise ValueError(f"{GUARD_ENV} 不是 {SCRIPT} 的指令")
    return parse_agy_args(tokens[at[0] + 1:])


def parse_agy_args(argv):
    try:
        return parse_args(argv)
    except SystemExit:
        raise ValueError(f"{GUARD_ENV} 的參數不完整") from None


def agy_edit(data):
    if not isinstance(data, dict):
        raise ValueError("輸入不是物件")
    call = data.get("toolCall")
    if not isinstance(call, dict):
        raise ValueError("沒有 toolCall")
    if call.get("name") not in AGY_TOOLS:
        raise ValueError(f"未知的工具 {call.get('name')!r}")
    args = call.get("args")
    path = args.get(AGY_KEY) if isinstance(args, dict) else None
    if not isinstance(path, str) or not path:
        raise ValueError(f"沒有可判定的 {AGY_KEY}")
    return {"tool_name": "Write", "tool_input": {"file_path": path}, "cwd": data.get("cwd")}


def agy_main():
    if os.environ.get("HERDR_TRACKS_AGENT") != "1":
        return 0
    value = os.environ.get(GUARD_ENV)
    if not value:
        return 0
    try:
        a = agy_guard_args(value)
        data = agy_edit(json.load(sys.stdin))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = decide(a, data)
        return agy_deny(err.getvalue().strip() or "已擋下") if rc else 0
    except Exception as e:
        return agy_deny(AGY_FAIL.format(why=f"{type(e).__name__}: {e}"))


def main(argv=None):
    a = parse_args(argv)
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return block("hook 收到無法解析的輸入（硬規則 hook 為 fail-closed，#428）")
    try:
        return decide(a, data)
    except Exception as e:
        return block(f"判定時發生錯誤（{type(e).__name__}），無法確認寫入範圍（硬規則 hook 為 fail-closed，#428）")


if __name__ == "__main__":
    sys.exit(agy_main() if sys.argv[1:] == [AGY_FLAG] else main())
