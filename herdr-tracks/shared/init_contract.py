#!/usr/bin/env python3
import json
import os
import re
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
STATES = ("done", "missing", "conflict")
REQUIRED_ITEMS = {"trust": 2, "issue-pr-templates": 2, "issue-lint-since": 1, "sandbox-consent": 1, "sandbox-image": 1, "agents-md": 1,
                  "role-chain": 1, "role-switch": 1, "same-vendor-override": 1, "target-repo": 1, "ws-harness": 1, "herdr-space": 1,
                  "workspace-code": 1, "status-line": 1, "commit-lint-since": 3}
Required = namedtuple("Required", "name version")


def items():
    return [Required(n, v) for n, v in REQUIRED_ITEMS.items()]


VERSION_FILE = os.path.join(HERE, "..", "VERSION")
SCHEMA = 1


def skill_version():
    with open(VERSION_FILE, encoding="utf-8") as f:
        return f.read().strip()


def _vkey(v):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v.strip()) if isinstance(v, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


def compare_versions(a, b):
    ka, kb = _vkey(a), _vkey(b)
    if ka is None or kb is None:
        return None
    return (ka > kb) - (ka < kb)


def marker_path(ws):
    return os.path.join(ws, ".herdr-tracks", "init.json")


def _entry_problem(e):
    if not isinstance(e, dict):
        return "not an object"
    v = e.get("version")
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        return "version is missing or not an integer >= 1"
    if e.get("state") not in STATES:
        return f"state is not one of {', '.join(STATES)}"
    c = e.get("completed_at")
    if e["state"] == "done" and not (isinstance(c, str) and c):
        return "a done item lacks completed_at"
    if e["state"] != "done" and c is not None:
        return "an unfinished item must not have completed_at"
    if "fingerprint" in e and not (isinstance(e["fingerprint"], str) and e["fingerprint"]):
        return "fingerprint is not a non-empty string"
    if "paths" in e and not (isinstance(e["paths"], list) and e["paths"] and all(isinstance(p, str) and p for p in e["paths"])):
        return "paths is not a non-empty list of strings"
    if "baseline" in e:
        b = e["baseline"]
        if not isinstance(b, dict):
            return "baseline is not an object"
        v = b.get("version")
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            return "baseline version is missing or not an integer >= 1"
        if "fingerprint" in b and not (isinstance(b["fingerprint"], str) and b["fingerprint"]):
            return "baseline fingerprint is not a non-empty string"
    return None


def load_marker(ws):
    path = marker_path(ws)
    out = {"path": path, "status": "absent", "reason": "", "skill_version": None, "items": {}, "problems": []}
    if not os.path.exists(path):
        return out

    def corrupt(why):
        out.update(status="corrupt", reason=why, skill_version=None, items={}, problems=[])
        return out
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        return corrupt(f"cannot read or parse: {e}")
    if not isinstance(d, dict):
        return corrupt("top level is not an object")
    if d.get("schema") != SCHEMA:
        return corrupt(f"schema is not {SCHEMA}")
    if not isinstance(d.get("skill_version"), str) or not d["skill_version"]:
        return corrupt("skill_version is missing")
    if not isinstance(d.get("items"), dict):
        return corrupt("items is missing or not an object")
    out.update(status="ok", skill_version=d["skill_version"])
    for name, e in d["items"].items():
        why = _entry_problem(e)
        if why:
            out["problems"].append(f"{name}: {why}")
        else:
            out["items"][name] = {"version": e["version"], "state": e["state"], "completed_at": e["completed_at"]}
            if "fingerprint" in e:
                out["items"][name]["fingerprint"] = e["fingerprint"]
            if "paths" in e:
                out["items"][name]["paths"] = list(e["paths"])
            if "baseline" in e:
                out["items"][name]["baseline"] = {k: e["baseline"][k] for k in ("version", "fingerprint") if k in e["baseline"]}
    return out
