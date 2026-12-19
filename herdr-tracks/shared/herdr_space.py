import json
import os
import subprocess


KEY = "herdr_space"


def run(*args):
    try:
        proc = subprocess.run(["herdr", "workspace", *args], capture_output=True, text=True,
                              timeout=10, check=True)
        return json.loads(proc.stdout)["result"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"herdr workspace {args[0]} failed: {exc}") from exc


def spaces():
    result = run("list")
    rows = result.get("workspaces") if isinstance(result, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid herdr workspace list")
    return rows


def resolve(name, rows):
    matches = [row for row in rows if row.get("label") == name]
    if not matches:
        return None
    if len(matches) > 1:
        raise ValueError(f"Multiple herdr spaces named {name!r}")
    wid = matches[0].get("workspace_id")
    if not isinstance(wid, str) or not wid.strip():
        raise ValueError(f"Invalid workspace ID for {name!r}")
    return wid


def configured_id(ws):
    path = os.path.join(ws, ".herdr-tracks", "settings", KEY + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            record = json.load(f)
    except FileNotFoundError:
        return None
    if not isinstance(record, dict) or record.get("key") != KEY or not isinstance(record.get("value"), str):
        raise ValueError("Invalid herdr_space setting")
    name = record["value"].strip()
    if not name:
        return None
    wid = resolve(name, spaces())
    if not wid:
        raise ValueError(f"Missing herdr space {name!r}")
    return wid
