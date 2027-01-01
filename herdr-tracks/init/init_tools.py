from pathlib import Path
import sys

from delegated_upgrade import checked
import guided
import init
from init_i18n import tr
import trust
import ws_harness
import ws_tools


def describe(rel, entry):
    return tr("tools.entry", path=rel, interpreter=entry["interpreter"], roles=", ".join(entry["roles"]),
              sha256=entry["sha256"])


def new_entry(ws, rel, interpreter, roles):
    if not ws_tools.valid_path(rel):
        raise init.InitError(tr("tools.bad_path", path=rel))
    if ws_tools.linked(ws, rel):
        raise init.InitError(tr("tools.linked", path=rel))
    if ws_tools.hard_linked(ws, rel):
        raise init.InitError(tr("tools.hard_linked", path=rel))
    sha256 = ws_tools.digest(ws, rel)
    if sha256 is None:
        raise init.InitError(tr("tools.not_file", path=rel))
    return dict(interpreter=interpreter, roles=sorted(set(roles)), sha256=sha256)


def confirm(prompt):
    sys.stdout.write(prompt)
    sys.stdout.flush()
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise init.InitError(tr("tools.cancel"))


def standard_digests(ws):
    return set(dict(ws_harness.codex_hook_hashes(ws, ws_harness.codex_hooks(ws)["hooks"])).values())


def installed_digests(ws):
    return dict(ws_harness.codex_hook_hashes(ws)) if (ws / ws_harness.CODEX_HOOKS).is_file() else {}


def sync_hooks(ws, home, tools):
    state = ws_harness.codex_hook_state(home)
    trusted = {digest for key, digest in installed_digests(ws).items()
               if state.get(key, {}).get("trusted_hash") == digest}
    standard = standard_digests(ws)
    init._atomic_write(ws / ws_tools.REGISTRY, ws_tools.dump(tools))
    updates, conflicts = ws_harness.tool_hook_updates(ws)
    if conflicts:
        raise init.InitError(tr("harness.conflict", paths=", ".join(conflicts)))
    if updates:
        if ws_harness.guard_outdated(ws):
            raise init.InitError(tr("tools.outdated"))
        for rel, text in updates.items():
            init._atomic_write(ws / rel, text)
        init._atomic_write(ws / ws_harness.MANIFEST, ws_harness.tool_hook_manifest(ws, updates))
        grant = ws_harness.grant_update(str(ws))
        if grant is not None:
            init._atomic_write(ws / ws_harness.GRANT, grant)
    trusted |= standard_digests(ws) - standard
    changes = {key: digest for key, digest in installed_digests(ws).items()
               if digest in trusted and state.get(key, {}).get("trusted_hash") != digest}
    trust.apply_hooks(home, changes, trust.backup_dir(ws))


def save(ws, home, tools):
    paths = [checked(ws, rel) for rel in (ws_tools.REGISTRY, ws_harness.CODEX_HOOKS, ws_harness.AGY_HOOKS,
                                          ws_harness.MANIFEST, ws_harness.GRANT)]
    before = {path: (path.read_bytes(), path.stat().st_mode) for path in paths if path.is_file()}
    try:
        sync_hooks(ws, home, tools)
    except BaseException:
        for path in paths:
            if path not in before:
                path.unlink(missing_ok=True)
            elif path.read_bytes() != before[path][0]:
                init._atomic_write(path, before[path][0].decode())
                path.chmod(before[path][1] & 0o777)
        raise


def update(ws, tools, args):
    if guided.is_agent() or not sys.stdin.isatty() or not sys.stdout.isatty():
        raise init.InitError(tr("tools.terminal"))
    init.ensure_outside_git(str(ws))
    if args.remove_tool is not None:
        rel = args.remove_tool
        if rel not in tools:
            raise init.InitError(tr("tools.unknown", path=rel))
        confirm(describe(rel, tools[rel]) + "\n" + tr("tools.confirm_remove"))
        del tools[rel]
        done = tr("tools.removed", path=rel)
    else:
        rel = args.register_tool
        entry = new_entry(ws, rel, args.interpreter, args.role)
        notice = "" if tools else tr("tools.first") + "\n"
        confirm(describe(rel, entry) + "\n" + notice + tr("tools.confirm_register"))
        tools[rel] = entry
        done = tr("tools.registered", path=rel)
    save(ws, args.home, tools)
    print(done)


def run(args):
    ws = Path(args.ws).resolve()
    if not ws.is_dir():
        raise init.InitError(tr("init.ws_missing", ws=ws))
    registering = args.register_tool is not None
    if (args.apply or args.yes or args.only or args.base or args.json
            or registering != bool(args.interpreter) or registering != bool(args.role)):
        raise init.InitError(tr("tools.options"))
    try:
        tools = ws_tools.load(ws)
        if args.list_tools:
            print("\n".join(describe(rel, entry) for rel, entry in sorted(tools.items())) or tr("tools.empty"))
        else:
            update(ws, tools, args)
    except (OSError, ValueError) as error:
        raise init.InitError(tr("tools.failed", path=ws / ws_tools.REGISTRY, error=error)) from error
    return 0
