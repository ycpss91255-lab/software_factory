import hashlib
import json
from pathlib import Path
import re

REGISTRY = ".herdr-tracks/tools.json"
INTERPRETERS = ("bash", "python3 -I")
ROLES = ("coordinator", "lead")
SAFE_PATH = re.compile(r"[\w.][\w.+@%-]*(?:/[\w.][\w.+@%-]*)*")


def valid_path(rel):
    return bool(SAFE_PATH.fullmatch(rel)) and not {".", ".."} & set(rel.split("/"))


def valid_entry(rel, entry):
    return (valid_path(rel) and isinstance(entry, dict) and isinstance(entry.get("sha256"), str)
            and entry.get("interpreter") in INTERPRETERS and isinstance(entry.get("roles"), list)
            and bool(entry["roles"]) and all(role in ROLES for role in entry["roles"]))


def load(ws):
    try:
        data = json.loads((Path(ws) / REGISTRY).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    tools = data.get("tools") if isinstance(data, dict) else None
    if not isinstance(tools, dict) or not all(valid_entry(rel, entry) for rel, entry in tools.items()):
        raise ValueError(REGISTRY)
    return tools


def dump(tools):
    return json.dumps({"tools": tools}, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def linked(ws, rel):
    path = Path(ws).resolve() / rel
    return path.resolve() != path


def hard_linked(ws, rel):
    path = Path(ws) / rel
    return path.is_file() and path.stat().st_nlink > 1


def digest(ws, rel):
    path = Path(ws) / rel
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
