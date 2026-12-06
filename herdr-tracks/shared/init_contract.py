#!/usr/bin/env python3
"""Contract shared by init and use (#287): marker format, version comparison, required item table. Read-only; writes nothing.

init (tdd-workflow-init) writes <ws>/.herdr-tracks/init.json; the use preflight of tdd-workflow reads it only through this module.
Only init writes the version into the marker; use only reads it and stops on a mismatch; the two sides must not each keep their own format or comparison rules.
REQUIRED_ITEMS holds the names and versions of init's registry; init_items takes its versions from here when registering items, and tests confirm the two agree.
"""
import json
import os
import re
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
STATES = ("done", "missing", "conflict")
REQUIRED_ITEMS = {"trust": 2, "issue-pr-templates": 1, "issue-lint-since": 1, "sandbox-consent": 1, "sandbox-image": 1, "agents-md": 1,
                  "role-chain": 1, "same-vendor-override": 1}
Required = namedtuple("Required", "name version")


def items():
    """Items the use preflight requires to be done (name and version)."""
    return [Required(n, v) for n, v in REQUIRED_ITEMS.items()]


VERSION_FILE = os.path.join(HERE, "..", "VERSION")
SCHEMA = 1


def skill_version():
    """Skill version, taken from herdr-tracks/VERSION."""
    with open(VERSION_FILE, encoding="utf-8") as f:
        return f.read().strip()


def _vkey(v):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v.strip()) if isinstance(v, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


def compare_versions(a, b):
    """-1, 0, 1; returns None if either side is not X.Y.Z (the caller decides how to handle it)."""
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
    return None


def load_marker(ws):
    """Read init.json; returns {path, status: absent|ok|corrupt, reason, skill_version, items, problems}.
    When corrupt (unparsable, top-level field missing or wrong type) items is empty and it is never treated as done; individual broken item records are dropped and listed in problems."""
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
    except (OSError, ValueError) as e:       # UnicodeDecodeError and JSONDecodeError are both ValueError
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
            if "fingerprint" in e:                 # optional content fingerprint (#333); older markers simply lack it
                out["items"][name]["fingerprint"] = e["fingerprint"]
            if "paths" in e:                       # paths a done item wrote outside ws (#389: trust locations)
                out["items"][name]["paths"] = list(e["paths"])
    return out
