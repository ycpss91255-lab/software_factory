import json
import os
import re
import subprocess


KEY = "herdr_space"
CODE_KEY = "workspace_code"
ROLES = ("lead", "test-writer", "builder", "tester", "review-spec", "review-standards", "review-final", "research")


def validate_code(code):
    if not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,4}", code):
        raise ValueError("Invalid workspace code")
    return code


def default_code(ws):
    stem = os.path.basename(ws).removesuffix("_ws").lower()
    return re.sub("[^a-z0-9_-]", "", stem).lstrip("-_0123456789")[:5] or None


def code_for(ws):
    if not ws:
        return None
    try:
        with open(os.path.join(ws, ".herdr-tracks", "settings", CODE_KEY + ".json"), encoding="utf-8") as f:
            record = json.load(f)
    except FileNotFoundError:
        return None
    if not isinstance(record, dict) or record.get("key") != CODE_KEY:
        raise ValueError("Invalid workspace_code setting")
    return validate_code(record.get("value"))


def box_code(box):
    return code_for(os.path.dirname(os.path.abspath(box))) if box else None


def prefix(code, issue):
    return f"{code}-i{issue}-" if code else f"i{issue}-"


def agent_name(code, issue, role, rnd=1):
    validate_code(code)
    if role not in ROLES or rnd < 1 or not re.fullmatch("[0-9]+", str(issue)):
        raise ValueError("Invalid issue, role or round")
    name = prefix(code, issue) + role + (f"-r{rnd}" if rnd > 1 else "")
    if len(name) > 32 or not re.fullmatch("[a-z0-9_-]+", name):
        raise ValueError(f"Invalid herdr name: {name}")
    return name


def check_available(ws, code):
    try:
        proc = subprocess.run(["herdr", "agent", "list"], capture_output=True, text=True,
                              timeout=10, check=True)
        agents = json.loads(proc.stdout)["result"]["agents"]
        if not isinstance(agents, list):
            raise TypeError("Invalid agent list")
        for agent in agents:
            name = agent.get("name") or ""
            if name == f"{code}-coordinator" or re.match(rf"{re.escape(code)}-i[0-9]+-", name):
                if agent.get("cwd") and os.path.realpath(agent["cwd"]) == os.path.realpath(ws):
                    continue
                raise ValueError(f"{code} already in use by {name}")
    except (OSError, subprocess.SubprocessError, KeyError, TypeError) as exc:
        raise ValueError(f"herdr agent list failed: {exc}") from exc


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
