from pathlib import Path
import sys

import guided
import init
from init_i18n import tr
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
        confirm(describe(rel, entry) + "\n" + tr("tools.confirm_register"))
        tools[rel] = entry
        done = tr("tools.registered", path=rel)
    init._atomic_write(ws / ws_tools.REGISTRY, ws_tools.dump(tools))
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
