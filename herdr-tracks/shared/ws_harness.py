import difflib
import hashlib
import json
import os
import shlex
import stat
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
AGY_EDIT_HOOK = "edit_scope_guard.py"
AGY_EDIT_TOOLS = ("write_file", "edit_file")
CLAUDE_SETTINGS = os.path.join(".claude", "settings.json")
CODEX_HOOKS = os.path.join(".codex", "hooks.json")
AGY_HOOKS = os.path.join(".agents", "hooks.json")
AGY_HOOK_NAME = "herdr-tracks"
AGY_FLAG = "--agy"
HOOK_TIMEOUT_S = 30
MANIFEST = os.path.join(".herdr-tracks", "harness.json")
DIFF_LIMIT = 4000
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
    edit = [{"type": "command", "command": hook_cmd(ws, AGY_EDIT_HOOK) + " " + AGY_FLAG, "timeout": HOOK_TIMEOUT_S}]
    return {AGY_HOOK_NAME: {"PreToolUse": [{"matcher": "run_command", "hooks": hooks},
                                           *({"matcher": t, "hooks": edit} for t in AGY_EDIT_TOOLS)]}}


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


def digest(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_manifest(ws):
    try:
        with open(os.path.join(ws, MANIFEST), encoding="utf-8") as f:
            files = json.load(f).get("files")
    except (OSError, ValueError, AttributeError):
        return {}
    return files if isinstance(files, dict) else {}


def _mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


def _record(ws, rel):
    p = os.path.join(ws, rel)
    return {"sha256": digest(_read(p)), "mode": _mode(p)}


def _untouched(ws, rel, rec):
    if not isinstance(rec, dict):
        return False
    try:
        return _record(ws, rel) == {"sha256": rec.get("sha256"), "mode": rec.get("mode")}
    except (OSError, UnicodeDecodeError):
        return False


def _diff(ws, rel, want):
    try:
        have = _read(os.path.join(ws, rel))
    except (OSError, UnicodeDecodeError):
        return ""
    text = "".join(difflib.unified_diff(have.splitlines(True), want.splitlines(True), f"a/{rel}", f"b/{rel}"))
    return text[:DIFF_LIMIT]


def inspect(ws, with_diff=False):
    man = load_manifest(ws)
    conflicts, todo, diffs = [], [], []
    for rel, kind, want in entries(ws):
        st = state_of(ws, rel, kind, want)
        if st == "missing" or (st == "differs" and kind == "app"):
            todo.append((rel, kind, want))
        elif st == "differs" and kind == "file" and _untouched(ws, rel, man.get(rel)):
            todo.append((rel, "update", want))
        elif st == "differs":
            conflicts.append(rel)
            if with_diff and kind == "file":
                diffs.append(_diff(ws, rel, want))
        elif kind == "file" and not _untouched(ws, rel, man.get(rel)):
            todo.append((rel, "record", want))
    return (conflicts, todo, "".join(diffs)) if with_diff else (conflicts, todo)


def manifest_text(ws):
    files = {rel: _record(ws, rel) for rel, kind, want in entries(ws)
             if kind == "file" and state_of(ws, rel, kind, want) == "ok"}
    return json_text({"files": files})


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
