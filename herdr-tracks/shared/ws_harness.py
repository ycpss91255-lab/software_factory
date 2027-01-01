import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import tomllib

import hook_merge
import tool_paths
import ws_tools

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
WS_GUARD = "ws_policy_guard.py"
HOOK_DEPLOYMENTS = {
    "gh_explicit_account.py": (("claude", "PreToolUse"), ("codex", "PreToolUse"), ("agy", "PreToolUse")),
    "no_edit_guard.py": (("claude", "PreToolUse"), ("codex", "PreToolUse")),
    "coordinator_watch.py": (("claude", "PreToolUse"),),
    WS_GUARD: (("claude", "PreToolUse"),),
    AGY_EDIT_HOOK: (("agy", "PreToolUse"),),
    "policy_guard.py": (("claude", "PreToolUse"), ("codex", "PreToolUse")),
    "rm_guard.py": "由 gh_explicit_account.py 呼叫，無需獨立註冊（#706）",
    "coordinator_stop.py": (("claude", "Stop"),),
}
PENDING_HOOK = re.compile(r"待 #(\d+)")
HOOK_IMPACTS = {
    "coordinator_stop.py": "the coordinator will not be reminded before stopping while issues can still be dispatched",
}
DEFAULT_IMPACT = "this standard check will not run"
AGY_EDIT_TOOLS = ("write_file", "edit_file")
CLAUDE_SETTINGS = os.path.join(".claude", "settings.json")
CODEX_HOOKS = os.path.join(".codex", "hooks.json")
AGY_HOOKS = os.path.join(".agents", "hooks.json")
AGY_HOOK_NAME = "herdr-tracks"
AGY_FLAG = "--agy"
HOOK_TIMEOUT_S = 30
MANIFEST = os.path.join(".herdr-tracks", "harness.json")
GRANT = ".herdr-tracks/upgrade-delegation.json"
HOOK_FILES = (CLAUDE_SETTINGS, CODEX_HOOKS, AGY_HOOKS)
DIFF_LIMIT = 4000
APP_KINDS = ("app", "app-exec")
RECORDED = ("file", *APP_KINDS)
CODEX_MARKERS = 'project_root_markers=[".herdr-tracks"]'


def app_dir(ws):
    return os.path.join(ws, APP_REL)


def hook_cmd(ws, script, *, codex=False):
    command = "python3 -I " + shlex.quote(os.path.join(app_dir(ws), "hooks", script))
    if codex and script in ("gh_explicit_account.py", WS_GUARD):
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
    bash = _bash_entries(ws)
    bash[0]["hooks"].append({"type": "command", "command": hook_cmd(ws, "policy_guard.py")})
    watch = {"matcher": "Bash|Monitor", "hooks": [
        {"type": "command", "command": hook_cmd(ws, "coordinator_watch.py")}
    ]}
    state = shlex.quote(os.path.join(ws, ".box", "coord", "state.json"))
    stop = {"type": "command", "command": hook_cmd(ws, "coordinator_stop.py") + " --state " + state}
    guard = {"matcher": "Bash|Monitor|Write|Edit|MultiEdit|NotebookEdit", "hooks": [
        {"type": "command", "command": hook_cmd(ws, WS_GUARD)}
    ]}
    return {"hooks": {"PreToolUse": [*bash, watch, guard], "Stop": [{"hooks": [stop]}]}}


def tools_registered(ws):
    try:
        return bool(ws_tools.load(ws))
    except (OSError, ValueError):
        return True


def codex_hooks(ws):
    entries = _bash_entries(ws, codex=True)
    entries[0]["hooks"].append({"type": "command", "command": hook_cmd(ws, "policy_guard.py", codex=True),
                                "timeout": HOOK_TIMEOUT_S})
    if tools_registered(ws):
        guard = {"type": "command", "command": hook_cmd(ws, WS_GUARD, codex=True), "timeout": HOOK_TIMEOUT_S}
        entries[0]["hooks"].append(guard)
        entries.append({"matcher": "apply_patch", "hooks": [dict(guard)]})
    return {"hooks": {"PreToolUse": entries}}


def agy_hooks(ws):
    guard = (WS_GUARD,) if tools_registered(ws) else ()
    hooks, edit = ([{"type": "command", "command": hook_cmd(ws, h) + " " + AGY_FLAG, "timeout": HOOK_TIMEOUT_S}
                    for h in scripts] for scripts in ((*AGY_COMMAND_HOOKS, *guard), (AGY_EDIT_HOOK, *guard)))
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


def load_grant(ws):
    path = Path(ws) / GRANT
    if path.is_symlink() or path.parent.is_symlink():
        return {}
    try:
        grant = json.loads(path.read_text(encoding="utf-8"))
        if grant.get("workspace") == os.path.realpath(ws):
            return grant
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def accepted_files(ws):
    files = load_grant(ws).get("accepted")
    return files if isinstance(files, dict) else {}


def refreshed(ws, accepted):
    out = dict(accepted)
    for rel, _, want in entries(ws):
        data = file_bytes(ws, rel) if rel in HOOK_FILES and rel in accepted else None
        if data is not None:
            record = accepted[rel] if isinstance(accepted[rel], dict) else {}
            out[rel] = dict(record, sha256=hashlib.sha256(data).hexdigest(), hooks=sorted(standard_hooks(rel, want)))
    return out


def grant_update(ws):
    grant = load_grant(ws)
    accepted = accepted_files(ws)
    updated = refreshed(ws, accepted)
    return json.dumps(dict(grant, accepted=updated)) if updated != accepted else None


def file_bytes(ws, rel):
    path = Path(ws) / rel
    if not path.is_symlink() and path.is_file() and path.resolve() == Path(ws).resolve() / rel:
        return path.read_bytes()
    return None


def matches(ws, rel, record):
    data = file_bytes(ws, rel)
    return (data is not None and isinstance(record, dict)
            and hashlib.sha256(data).hexdigest() == record.get("sha256"))


def hook_section(rel):
    return AGY_HOOK_NAME if rel == AGY_HOOKS else "hooks"


def standard_hooks(rel, want):
    return hook_merge.names(json.loads(want)[hook_section(rel)])


def known_hooks(*records):
    lists = [record["hooks"] for record in records
             if isinstance(record, dict) and isinstance(record.get("hooks"), list)]
    return {item for items in lists for item in items} if lists else None


def merged_hooks(ws, rel, want, record, entry):
    if not os.path.lexists(os.path.join(ws, rel)) or _untouched(ws, rel, entry):
        base = want
    elif (record is None and not isinstance(entry, dict)) or file_bytes(ws, rel) is None:
        return None
    else:
        base = _read(os.path.join(ws, rel))
    try:
        settings = json.loads(base)
        if settings.get("disableAllHooks"):
            return None
        events = settings.setdefault(hook_section(rel), {})
        known = known_hooks(record, entry)
        if known is None:
            known = hook_merge.installed(events, os.path.join(app_dir(ws), "hooks"))
        hook_merge.merge(events, json.loads(want)[hook_section(rel)], known,
                         hook_merge.disabled(record, standard_hooks(rel, want)))
        return base if settings == json.loads(base) else json_text(settings)
    except hook_merge.ERRORS:
        return None


def customized(ws, rel, man):
    return os.path.lexists(os.path.join(ws, rel)) and not _untouched(ws, rel, man.get(rel))


def accepted_hooks(ws, rel, want, have, entry):
    guards = {item for item in standard_hooks(rel, want) if hook_merge.is_guard(item)}
    known = known_hooks(entry)
    try:
        settings = json.loads(have)
        events = settings[hook_section(rel)]
        present = hook_merge.names(events)
        if settings.get("disableAllHooks") or not (guards if known is None else guards & known) <= present:
            return None
        return sorted(hook_merge.installed(events, os.path.join(app_dir(ws), "hooks")) if known is None else known)
    except hook_merge.ERRORS:
        return None


def _resolve(ws, rel, want, accepted, man):
    if rel not in HOOK_FILES:
        return want, False
    try:
        merged = merged_hooks(ws, rel, want, accepted.get(rel), man.get(rel))
    except (OSError, UnicodeDecodeError):
        merged = None
    return (want, False) if merged is None else (merged, True)


def _recorded(ws, rel, standard, entry):
    if rel in HOOK_FILES and known_hooks(entry) == standard_hooks(rel, standard):
        return True
    return _untouched(ws, rel, entry)


def _hook_changes(ws, rel, want):
    try:
        old = standard_hooks(rel, _read(os.path.join(ws, rel)))
    except (OSError, *hook_merge.ERRORS):
        old = set()
    new = standard_hooks(rel, want)
    return sorted("- " + h for h in old - new) + sorted("+ " + h for h in new - old)


def inspect(ws, with_diff=False, accepted=None, skipped=None, *, ents=None):
    if accepted is None:
        accepted = accepted_files(ws)
    man = load_manifest(ws)
    conflicts, todo, diffs = [], [], []
    if ents is None:
        ents = entries(ws)
    for rel, kind, standard in ents:
        if kind == "file" and rel in accepted and rel not in HOOK_FILES:
            if not matches(ws, rel, accepted[rel]):
                conflicts.append(rel)
            elif skipped is not None:
                skipped[rel] = []
            continue
        want, managed = _resolve(ws, rel, standard, accepted, man)
        if managed and rel in accepted and skipped is not None:
            skipped[rel] = _hook_changes(ws, rel, want)
        st = state_of(ws, rel, kind, want)
        if st == "missing" or (st == "differs" and kind in APP_KINDS):
            todo.append((rel, kind, want))
        elif st == "differs" and kind == "file" and (managed or _untouched(ws, rel, man.get(rel))):
            todo.append((rel, "update", want))
        elif st == "differs":
            conflicts.append(rel)
            if with_diff and kind == "file":
                diffs.append(_diff(ws, rel, want))
        elif kind in RECORDED and not _recorded(ws, rel, standard, man.get(rel)):
            todo.append((rel, "record", want))
    todo += [(rel, "remove", "") for rel in extra_app_files(ws, ents)]
    return (conflicts, todo, "".join(diffs)) if with_diff else (conflicts, todo)


def manifest_text(ws, accepted=None):
    if accepted is None:
        accepted = accepted_files(ws)
    man = load_manifest(ws)
    files = {}
    for rel, kind, standard in entries(ws):
        if kind not in RECORDED:
            continue
        want, _ = _resolve(ws, rel, standard, accepted, man)
        if state_of(ws, rel, kind, want) != "ok":
            continue
        files[rel] = _record(ws, rel) if want == standard else {}
        if rel in HOOK_FILES:
            files[rel]["hooks"] = sorted(standard_hooks(rel, standard))
    return json_text({"files": files})


def tool_hook_updates(ws):
    accepted, man = accepted_files(ws), load_manifest(ws)
    updates, conflicts = {}, []
    settings = hook_settings(ws)
    for rel in (CODEX_HOOKS, AGY_HOOKS):
        want, managed = _resolve(ws, rel, json_text(settings[rel]), accepted, man)
        if state_of(ws, rel, "file", want) == "ok":
            continue
        if managed:
            updates[rel] = want
        else:
            conflicts.append(rel)
    return updates, conflicts


def tool_hook_manifest(ws, updates):
    files, settings = load_manifest(ws), hook_settings(ws)
    for rel, text in updates.items():
        standard = json_text(settings[rel])
        files[rel] = _record(ws, rel) if text == standard else {}
        files[rel]["hooks"] = sorted(standard_hooks(rel, standard))
    return json_text({"files": files})


def guard_outdated(ws):
    folders = tuple(os.path.join(APP_REL, part) + os.sep for part in ("hooks", "shared"))
    return [rel for rel, kind, want in entries(ws)
            if rel.startswith(folders) and state_of(ws, rel, kind, want) != "ok"]


def drift(ws):
    src = tool_paths.source_root(APP_SRC)
    if not src:
        return None
    ents = entries(ws, src)
    man = load_manifest(ws)
    out = [] if os.path.isfile(os.path.join(ws, MANIFEST)) else [MANIFEST]
    unrecorded = False
    accepted = accepted_files(ws)
    for rel, kind, standard in ents:
        if kind == "file" and rel in accepted and rel not in HOOK_FILES:
            if not matches(ws, rel, accepted[rel]):
                out.append(rel)
            continue
        want, _ = _resolve(ws, rel, standard, accepted, man)
        if state_of(ws, rel, kind, want) != "ok":
            out.append(rel)
        elif kind in RECORDED and not _recorded(ws, rel, standard, man.get(rel)):
            unrecorded = True
    if unrecorded and MANIFEST not in out:
        out.append(MANIFEST)
    return out + extra_app_files(ws, ents)


def hook_status(ws):
    accepted = accepted_files(ws)
    lacking, disabled = [], []
    for rel, settings in ((CLAUDE_SETTINGS, claude_settings(ws)), (CODEX_HOOKS, codex_hooks(ws)),
                          (AGY_HOOKS, agy_hooks(ws))):
        standard = hook_merge.names(settings[hook_section(rel)])
        off = hook_merge.disabled(accepted.get(rel), standard)
        for item in sorted(off):
            impact = next((text for script, text in HOOK_IMPACTS.items() if script in item), DEFAULT_IMPACT)
            disabled.append((rel, item, impact))
        try:
            local = json.loads(_read(os.path.join(ws, rel)))
            present = hook_merge.names(local.get(hook_section(rel), {}))
        except FileNotFoundError:
            present = set()
        except (OSError, *hook_merge.ERRORS):
            continue
        lacking += [(rel, item) for item in sorted(standard - off - present)]
    return lacking, disabled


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
        for script in (*BASH_HOOKS, "policy_guard.py", WS_GUARD):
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
