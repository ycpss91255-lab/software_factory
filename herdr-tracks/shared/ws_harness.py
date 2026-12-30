import difflib
import hashlib
import json
import os
import re
import shlex
import stat
import tomllib

import tool_paths

HERE = os.path.dirname(os.path.abspath(__file__))
APP_SRC = os.path.abspath(os.path.join(HERE, ".."))
SKILLS_SRC = os.path.abspath(os.path.join(APP_SRC, "..", "skills"))
SKILLS = ("tdd-workflow", "tdd-workflow-init")
AGENTS_TEMPLATE = os.path.join(SKILLS_SRC, "tdd-workflow-init", "templates", "ws", "AGENTS.md")
APP_PARTS = ("hooks", "gates", "shared", "use", "tools", "sandbox", os.path.join("init", "i18n"), "VERSION", "policy.default.toml")
APP_REL = os.path.join(".herdr-tracks", "app")
SKIP_DIRS = ("__pycache__",)
SKILL_INSTALL = "copy"
AGY_COMMAND_HOOKS = ("gh_explicit_account.py",)
BASH_HOOKS = (*AGY_COMMAND_HOOKS, "no_edit_guard.py")
AGY_EDIT_HOOK = "edit_scope_guard.py"
HOOK_DEPLOYMENTS = {
    "gh_explicit_account.py": (("claude", "PreToolUse"), ("codex", "PreToolUse"), ("agy", "PreToolUse")),
    "no_edit_guard.py": (("claude", "PreToolUse"), ("codex", "PreToolUse")),
    "coordinator_watch.py": (("claude", "PreToolUse"),),
    AGY_EDIT_HOOK: (("agy", "PreToolUse"),),
    "policy_guard.py": (("codex", "PreToolUse"),),
    "rm_guard.py": "由 gh_explicit_account.py 呼叫，無需獨立註冊（#706）",
    "coordinator_stop.py": (("claude", "Stop"),),
}
AGY_EDIT_TOOLS = ("write_file", "edit_file")
CLAUDE_SETTINGS = os.path.join(".claude", "settings.json")
CODEX_HOOKS = os.path.join(".codex", "hooks.json")
AGY_HOOKS = os.path.join(".agents", "hooks.json")
AGY_HOOK_NAME = "herdr-tracks"
AGY_FLAG = "--agy"
HOOK_TIMEOUT_S = 30
MANIFEST = os.path.join(".herdr-tracks", "harness.json")
DIFF_LIMIT = 4000
APP_KINDS = ("app", "app-exec")
RECORDED = ("file", *APP_KINDS)
CODEX_MARKERS = 'project_root_markers=[".herdr-tracks"]'


def app_dir(ws):
    return os.path.join(ws, APP_REL)


def hook_cmd(ws, script, *, codex=False):
    command = "python3 -I " + shlex.quote(os.path.join(app_dir(ws), "hooks", script))
    if codex and script == "gh_explicit_account.py":
        command += " --codex"
    return command


def _bash_entries(ws, codex=False):
    hooks = []
    for script in BASH_HOOKS:
        hook = {"type": "command", "command": hook_cmd(ws, script, codex=codex)}
        if codex:
            hook["timeout"] = HOOK_TIMEOUT_S
        hooks.append(hook)
    return [{"matcher": "Bash", "hooks": hooks}]


def claude_settings(ws):
    watch = {"matcher": "Bash|Monitor", "hooks": [
        {"type": "command", "command": hook_cmd(ws, "coordinator_watch.py")}
    ]}
    state = shlex.quote(os.path.join(ws, ".box", "coord", "state.json"))
    stop = {"type": "command", "command": hook_cmd(ws, "coordinator_stop.py") + " --state " + state}
    return {"hooks": {"PreToolUse": [*_bash_entries(ws), watch], "Stop": [{"hooks": [stop]}]}}


def codex_hooks(ws):
    entries = _bash_entries(ws, codex=True)
    entries[0]["hooks"].append({"type": "command", "command": hook_cmd(ws, "policy_guard.py", codex=True),
                                "timeout": HOOK_TIMEOUT_S})
    return {"hooks": {"PreToolUse": entries}}


def agy_hooks(ws):
    hooks = [{"type": "command", "command": hook_cmd(ws, h) + " " + AGY_FLAG, "timeout": HOOK_TIMEOUT_S} for h in AGY_COMMAND_HOOKS]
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


def _app_file(path):
    return ("app-exec" if os.stat(path).st_mode & stat.S_IXUSR else "app"), _read(path)


def _sources(src):
    if src is None or os.path.abspath(src) == APP_SRC:
        return APP_SRC, SKILLS_SRC, AGENTS_TEMPLATE
    skills = os.path.abspath(os.path.join(src, "..", "skills"))
    return os.path.abspath(src), skills, os.path.join(skills, "tdd-workflow-init", "templates", "ws", "AGENTS.md")


def workspace_claude_settings(ws):
    settings = claude_settings(ws)
    path = os.path.join(ws, CLAUDE_SETTINGS)
    if os.path.isfile(path) and not os.path.islink(path):
        try:
            current = json.loads(_read(path))
        except (OSError, ValueError):
            return settings
        if isinstance(current, dict) and "statusLine" in current:
            settings["statusLine"] = current["statusLine"]
    return settings


def hook_settings(ws, *, include_personal=False):
    claude = workspace_claude_settings(ws) if include_personal else claude_settings(ws)
    return {CLAUDE_SETTINGS: claude, CODEX_HOOKS: codex_hooks(ws), AGY_HOOKS: agy_hooks(ws)}


def _installed_roots(ws, names):
    yield ws
    for rel in names:
        try:
            settings = json.loads(_read(os.path.join(ws, rel)))
            events = settings.get("hooks", settings.get(AGY_HOOK_NAME))
            command = events["PreToolUse"][0]["hooks"][0]["command"]
            if not isinstance(command, str):
                continue
            script = shlex.split(command)[2]
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue
        root, separator, _ = script.rpartition(os.sep + APP_REL + os.sep)
        if separator:
            yield root


def release_hashes(ws, ents):
    source = os.path.join(APP_REL, tool_paths.SOURCE_FILE)
    hashes = {rel: digest(text) for rel, kind, text in ents if kind in RECORDED and rel != source}
    installed = {rel: rec.get("sha256") for rel, rec in load_manifest(ws).items()
                 if isinstance(rec, dict) and rel != source}
    canonical = {rel: digest(json_text(settings)) for rel, settings in hook_settings("<ws>").items()}
    hashes.update(canonical)
    for root in _installed_roots(ws, canonical.keys() & installed.keys()):
        for name, rendered in hook_settings(root).items():
            if installed.get(name) == digest(json_text(rendered)):
                installed[name] = canonical[name]
        if all(installed.get(name, value) == value for name, value in canonical.items()):
            break
    return hashes, installed


def entries(ws, src=None):
    app_src, skills_src, template = _sources(src)
    out = [("AGENTS.md", "file", _read(template)),
           ("CLAUDE.md", "link", "AGENTS.md"),
           (os.path.join(".claude", "skills"), "link", os.path.join("..", ".agents", "skills"))]
    settings = hook_settings(ws, include_personal=True)
    out.extend((rel, "file", json_text(value)) for rel, value in settings.items())
    for n in SKILLS:
        sdir = os.path.join(skills_src, n)
        dest = os.path.join(".agents", "skills", n)
        if SKILL_INSTALL == "link":
            out.append((dest, "link", sdir))
        else:
            out += [(os.path.join(dest, rel), "file", _read(os.path.join(sdir, rel))) for rel in _files(sdir)]
    parts = [(part, os.path.join(app_src, part)) for part in APP_PARTS]
    parts.append((tool_paths.WORKTREE_SCRIPTS, tool_paths.worktree_scripts(app_src)))
    for part, pdir in parts:
        rels = _files(pdir) if os.path.isdir(pdir) else [""]
        out += [(os.path.normpath(os.path.join(APP_REL, part, rel)), *_app_file(os.path.normpath(os.path.join(pdir, rel))))
                for rel in rels]
    out.append((os.path.join(APP_REL, tool_paths.SOURCE_FILE), "app", json_text(tool_paths.source_record(app_src))))
    return out


def extra_app_files(ws, ents):
    root = app_dir(ws)
    if not os.path.isdir(root):
        return []
    want = {rel for rel, kind, _ in ents if kind in APP_KINDS}
    return [rel for rel in (os.path.join(APP_REL, r) for r in _files(root)) if rel not in want]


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
    if kind == "app-exec" and not _mode(p) & stat.S_IXUSR:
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
    text = _read(p)
    if rel == CLAUDE_SETTINGS:
        try:
            settings = json.loads(text)
        except ValueError:
            settings = None
        if isinstance(settings, dict) and "statusLine" in settings and json_text(settings) == text:
            del settings["statusLine"]
            text = json_text(settings)
    return {"sha256": digest(text), "mode": _mode(p)}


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


def inspect(ws, with_diff=False, *, ents=None):
    man = load_manifest(ws)
    conflicts, todo, diffs = [], [], []
    if ents is None:
        ents = entries(ws)
    for rel, kind, want in ents:
        st = state_of(ws, rel, kind, want)
        if st == "missing" or (st == "differs" and kind in APP_KINDS):
            todo.append((rel, kind, want))
        elif st == "differs" and kind == "file" and _untouched(ws, rel, man.get(rel)):
            todo.append((rel, "update", want))
        elif st == "differs":
            conflicts.append(rel)
            if with_diff and kind == "file":
                diffs.append(_diff(ws, rel, want))
        elif kind in RECORDED and not _untouched(ws, rel, man.get(rel)):
            todo.append((rel, "record", want))
    todo += [(rel, "remove", "") for rel in extra_app_files(ws, ents)]
    return (conflicts, todo, "".join(diffs)) if with_diff else (conflicts, todo)


def manifest_text(ws):
    files = {rel: _record(ws, rel) for rel, kind, want in entries(ws)
             if kind in RECORDED and state_of(ws, rel, kind, want) == "ok"}
    return json_text({"files": files})


def drift(ws):
    src = tool_paths.source_root(APP_SRC)
    if not src:
        return None
    ents = entries(ws, src)
    man = load_manifest(ws)
    out = [] if os.path.isfile(os.path.join(ws, MANIFEST)) else [MANIFEST]
    unrecorded = False
    for rel, kind, want in ents:
        if state_of(ws, rel, kind, want) != "ok":
            out.append(rel)
        elif kind in RECORDED and not _untouched(ws, rel, man.get(rel)):
            unrecorded = True
    if unrecorded and MANIFEST not in out:
        out.append(MANIFEST)
    return out + extra_app_files(ws, ents)


def codex_hook_hashes(ws, events=None):
    path = os.path.join(os.path.realpath(ws), CODEX_HOOKS)
    if events is None:
        with open(path, encoding="utf-8") as f:
            events = json.load(f)["hooks"]
    for name, groups in events.items():
        event = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
        for i, group in enumerate(groups):
            for j, hook in enumerate(group["hooks"]):
                identity = {"event_name": event, "matcher": group.get("matcher"), "hooks": [{"async": False, **hook}]}
                raw = json.dumps(identity, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                yield f"{path}:{event}:{i}:{j}", "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def product_hook_hashes(ws, installing):
    events = codex_hooks(ws)["hooks"]
    if not installing:
        commands = set()
        for script in (*BASH_HOOKS, "policy_guard.py"):
            rel = os.path.join(APP_REL, "hooks", script)
            source = _read(os.path.join(APP_SRC, "hooks", script))
            if state_of(ws, rel, "file", source) == "ok":
                commands.add(hook_cmd(ws, script, codex=True))
        for group in events["PreToolUse"]:
            group["hooks"] = [h for h in group["hooks"] if h["command"] in commands]
    return dict(codex_hook_hashes(ws, events))


def codex_hook_state(home):
    p = os.path.join(home, ".codex", "config.toml")
    try:
        with open(p, "rb") as f:
            return tomllib.load(f).get("hooks", {}).get("state", {})
    except FileNotFoundError:
        return {}


def codex_hook_trusted(home, ws):
    try:
        state = codex_hook_state(home)
        hashes = dict(codex_hook_hashes(ws))
        return bool(hashes) and all(state.get(k, {}).get("trusted_hash") == v for k, v in hashes.items())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def codex_trust_command(ws):
    return f"cd {shlex.quote(ws)} && codex --no-daemon -c {shlex.quote(CODEX_MARKERS)}"
