import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import team_layout  # noqa: E402
import herdr_space  # noqa: E402

EXIT = 8


class Conflict(Exception):
    pass


def check(code, issue, workspace, box, run, names, *, dispatch=False, repair=True):
    h = team_layout.Herdr(run, workspace=workspace)
    coord = f"{code}-coordinator"
    expected = set(names) | {coord, herdr_space.agent_name(code, issue, "lead")}
    print(json.dumps({"names": sorted(expected)}), file=sys.stderr)
    table, _ = team_layout.load_table(box, issue)
    slots = table["slots"] if table and table.get("workspace") == workspace else {}
    caller = os.environ.get("HERDR_PANE_ID") if dispatch else (table or {}).get("coordinator_pane")
    allowed = {coord: caller} if caller else {}
    for key, pane in slots.items():
        allowed[team_layout.slot_name(code, issue, key)] = pane
    for name in expected:
        base, _, rnd = name.rpartition("-r")
        role = base.removeprefix(herdr_space.prefix(code, issue))
        if rnd.isdigit() and base in allowed and (role == "tester" or role.startswith("review-")):
            allowed[name] = allowed[base]

    def registered(row):
        return bool(row.get("pane_id") and row.get("workspace_id") == workspace and table and table.get("tab_id")
                and row.get("tab_id") == table["tab_id"] and row.get("pane_id") in slots.values())

    conflicts = []
    try:
        agents = h.call("agent", "list")["agents"]
        panes = h.call("pane", "list", *h._ws())["panes"]
        if not caller and not dispatch and slots:
            current_pane = os.environ.get("HERDR_PANE_ID")
            coordinators = {p["pane_id"]: p.get("cwd") for p in panes
                            if p.get("pane_id") and p.get("label") == coord
                            and p.get("workspace_id", workspace) == workspace}
            src = os.path.join(os.path.dirname(box), "src")
            candidates = [pane for pane, cwd in coordinators.items() if cwd == src]
            if current_pane in coordinators and os.environ.get("HERDR_WORKSPACE_ID", workspace) == workspace:
                caller = allowed[coord] = current_pane
            elif len(candidates) == 1:
                caller = allowed[coord] = candidates[0]
        for row in agents:
            name, pane = row.get("name"), row.get("pane_id")
            if name not in expected:
                continue
            wid = row.get("workspace_id")
            if name == coord:
                if not caller and row.get("cwd") == os.path.dirname(box):
                    allowed[name] = pane
                if pane and allowed.get(name) == pane:
                    continue
            elif registered(row):
                allowed[name] = pane
                continue
            conflicts.append(f"{name} @ {wid} ({pane})")
        for row in panes:
            name = row.get("label")
            if row.get("workspace_id", workspace) != workspace or name not in expected:
                continue
            if (not row.get("pane_id") or allowed.get(name) != row["pane_id"]
                    or (name != coord and not registered(row))):
                conflicts.append(f"{name} @ {workspace} ({row.get('pane_id')})")
        if conflicts:
            raise Conflict("名稱衝突：" + "、".join(conflicts))
        if not repair:
            return
        if dispatch and caller and not any(p.get("pane_id") == caller and p.get("label") == coord for p in panes):
            h.call("pane", "rename", caller, coord)
            team_layout.record(box, issue, f"pane {caller} 標籤改為 {coord}")
        if not dispatch and slots:
            live = {p.get("pane_id") for p in panes if p.get("tab_id") == table["tab_id"]}
            current = {k: p for k, p in slots.items() if p in live}
            team_layout.repair_labels(h, dict(table, slots=current), box)
    except (team_layout.TeamLayoutError, KeyError, TypeError, AttributeError) as exc:
        raise Conflict(f"無法核對 herdr 名稱：{exc}") from exc


def planned(code, issue, rnd=1, writers=1):
    names = [herdr_space.agent_name(code, issue, role, rnd if role.startswith("review-") or role == "tester" else 1)
             for role in herdr_space.ROLES if role != "test-writer"]
    return names + [herdr_space.agent_name(code, issue, "test-writer", i) for i in range(1, writers + 1)]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--ws", required=True)
    parser.add_argument("--issue", type=int, required=True)
    parser.add_argument("--round", type=int, default=1)
    parser.add_argument("--writers", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        code = herdr_space.code_for(args.ws)
        workspace = herdr_space.configured_id(args.ws) or os.environ.get("HERDR_WORKSPACE_ID")
        check(code, args.issue, workspace, os.path.join(args.ws, ".box"), None,
              planned(code, args.issue, args.round, args.writers), repair=False)
    except (ValueError, Conflict) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
