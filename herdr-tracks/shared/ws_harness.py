import json
import os
import shlex
import tomllib

import tool_paths

HERE = os.path.dirname(os.path.abspath(__file__))
APP_SRC = os.path.abspath(os.path.join(HERE, ".."))
SKILLS_SRC = os.path.abspath(os.path.join(APP_SRC, "..", ".agents", "skills"))
SKILLS = ("tdd-workflow", "tdd-workflow-init")
AGENTS_TEMPLATE = os.path.join(SKILLS_SRC, "tdd-workflow-init", "templates", "ws", "AGENTS.md")
APP_PARTS = ("hooks", "gates", "shared", "use", "tools", "VERSION", "policy.default.toml")
APP_REL = os.path.join(".herdr-tracks", "app")
SKIP_DIRS = ("__pycache__",)
SKILL_INSTALL = "copy"
BASH_HOOKS = ("gh_explicit_account.py",)
CLAUDE_SETTINGS = os.path.join(".claude", "settings.json")
CODEX_HOOKS = os.path.join(".codex", "hooks.json")
AGY_HOOKS = os.path.join(".agents", "hooks.json")
AGY_HOOK_NAME = "herdr-tracks"
AGY_FLAG = "--agy"
HOOK_TIMEOUT_S = 30
CODEX_MARKERS = 'project_root_markers=[".herdr-tracks"]'


def app_dir(ws):
    return os.path.join(ws, APP_REL)


def hook_cmd(ws, script):
    return "python3 -I " + shlex.quote(os.path.join(app_dir(ws), "hooks", script))


def _bash_entries(ws, timeout=False):
    hooks = [dict({"type": "command", "command": hook_cmd(ws, h)}, **({"timeout": HOOK_TIMEOUT_S} if timeout else {}))
             for h in BASH_HOOKS]
    return [{"matcher": "Bash", "hooks": hooks}]


def claude_settings(ws):
    return {"hooks": {"PreToolUse": _bash_entries(ws)}}


def codex_hooks(ws):
    return {"hooks": {"PreToolUse": _bash_entries(ws, timeout=True)}}


def agy_hooks(ws):
    hooks = [{"type": "command", "command": hook_cmd(ws, h) + " " + AGY_FLAG, "timeout": HOOK_TIMEOUT_S} for h in BASH_HOOKS]
    return {AGY_HOOK_NAME: {"PreToolUse": [{"matcher": "run_command", "hooks": hooks}]}}


def json_text(d):
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n"


def _files(root):
    out = []
    for d, dirs, names in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for n in sorted(names):
            if n.endswith(".pyc"):
                continue
            out.append(os.path.relpath(os.path.join(d, n), root))
    return out


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def entries(ws):
    out = [("AGENTS.md", "file", _read(AGENTS_TEMPLATE)),
           ("CLAUDE.md", "link", "AGENTS.md"),
           (os.path.join(".claude", "skills"), "link", os.path.join("..", ".agents", "skills")),
           (CLAUDE_SETTINGS, "file", json_text(claude_settings(ws))),
           (CODEX_HOOKS, "file", json_text(codex_hooks(ws))),
           (AGY_HOOKS, "file", json_text(agy_hooks(ws)))]
    for n in SKILLS:
        src = os.path.join(SKILLS_SRC, n)
        dest = os.path.join(".agents", "skills", n)
        if SKILL_INSTALL == "link":
            out.append((dest, "link", src))
        else:
            out += [(os.path.join(dest, rel), "file", _read(os.path.join(src, rel))) for rel in _files(src)]
    for part in APP_PARTS:
        src = os.path.join(APP_SRC, part)
        rels = _files(src) if os.path.isdir(src) else [""]
        out += [(os.path.normpath(os.path.join(APP_REL, part, rel)), "app", _read(os.path.normpath(os.path.join(src, rel))))
                for rel in rels]
    out.append((os.path.join(APP_REL, tool_paths.SOURCE_FILE), "app", json_text(tool_paths.source_record(APP_SRC))))
    return out


def state_of(ws, rel, kind, want):
    p = os.path.join(ws, rel)
    if kind == "link":
        if not os.path.lexists(p):
            return "missing"
        return "ok" if os.path.islink(p) and os.readlink(p) == want else "differs"
    if not os.path.lexists(p):
        return "missing"
    if os.path.islink(p) or not os.path.isfile(p):
        return "differs"
    try:
        have = _read(p)
    except (OSError, UnicodeDecodeError):
        return "differs"
    return "ok" if have == want else "differs"


def inspect(ws):
    rows = [(rel, kind, want, state_of(ws, rel, kind, want)) for rel, kind, want in entries(ws)]
    conflicts = [rel for rel, kind, _, st in rows if st == "differs" and kind != "app"]
    todo = [(rel, kind, want) for rel, kind, want, st in rows if st == "missing" or (st == "differs" and kind == "app")]
    return conflicts, todo


def codex_hook_keys(ws):
    path = os.path.join(ws, CODEX_HOOKS)
    return [f"{path}:pre_tool_use:0:{j}" for j in range(len(BASH_HOOKS))]


def codex_hook_trusted(home, ws):
    p = os.path.join(home, ".codex", "config.toml")
    try:
        with open(p, "rb") as f:
            state = ((tomllib.load(f).get("hooks") or {}).get("state")) or {}
    except (OSError, ValueError):
        return False
    return all(isinstance(state.get(k), dict) and state[k].get("trusted_hash") for k in codex_hook_keys(ws))


def codex_trust_command(ws):
    return f"cd {shlex.quote(ws)} && codex --no-daemon -c {shlex.quote(CODEX_MARKERS)}"
