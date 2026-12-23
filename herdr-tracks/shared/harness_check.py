import json
import os
import shlex

import target
import trust
import ws_harness

HOOK_FILES = (ws_harness.CLAUDE_SETTINGS, ws_harness.CODEX_HOOKS, ws_harness.AGY_HOOKS)


def required(ws):
    return ["AGENTS.md", "CLAUDE.md", os.path.join(".claude", "skills"), *HOOK_FILES,
            *[os.path.join(".agents", "skills", n, "SKILL.md") for n in ws_harness.SKILLS], ws_harness.APP_REL]


def commands(d):
    out = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("type") == "command" and isinstance(x.get("command"), str):
                out.append(x["command"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(d)
    return out


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def dead_reason(cmd):
    if "CLAUDE_PROJECT_DIR" in cmd:
        return "uses $CLAUDE_PROJECT_DIR"
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return "cannot be parsed"
    for i, t in enumerate(tokens):
        if "/" not in t and os.sep not in t:
            continue
        if not os.path.isabs(t):
            return f"uses the relative path {t}"
        if i == 4 and tokens[3] == "--state" and os.path.basename(tokens[2]) == "coordinator_stop.py":
            continue
        if not os.path.exists(t):
            return f"points at the missing program {t}"
    return None


def _hook_problems(ws):
    out = []
    for rel in HOOK_FILES:
        p = os.path.join(ws, rel)
        if not os.path.isfile(p):
            continue
        try:
            d = _load(p)
        except (OSError, ValueError) as e:
            out.append(f"<ws>/{rel} cannot be parsed ({type(e).__name__}); rerun init")
            continue
        for cmd in commands(d):
            why = dead_reason(cmd)
            if why:
                out.append(f"Hook in <ws>/{rel} {why}: {cmd}; rerun init")
    return out


def _has_workflow_skill(d):
    try:
        return [n for n in sorted(os.listdir(d)) if n.startswith("tdd-workflow")]
    except OSError:
        return []


def _target_problems(ws):
    try:
        t = target.path(ws)
    except ValueError:
        return []
    if not os.path.isdir(t):
        return []
    out = []
    for n in _has_workflow_skill(os.path.join(t, ".agents", "skills")):
        out.append(f"The target repo has the skill {os.path.join('.agents', 'skills', n)}; the harness lives at <ws> now (#620), remove it from the repo")
    link = os.path.join(t, ".claude", "skills")
    if os.path.lexists(link) and _has_workflow_skill(link):
        out.append(f"The target repo has {os.path.join('.claude', 'skills')} pointing at the tdd-workflow skills; the harness lives at <ws> now (#620), remove it from the repo")
    st = os.path.join(t, ws_harness.CLAUDE_SETTINGS)
    try:
        cmds = commands(_load(st)) if os.path.isfile(st) else []
    except (OSError, ValueError):
        cmds = []
    if any("herdr-tracks" in c for c in cmds):
        out.append(f"The target repo's {ws_harness.CLAUDE_SETTINGS} registers herdr-tracks hooks; the harness lives at <ws> now (#620), remove them from the repo")
    return out


def problems(ws):
    out = [f"<ws> harness is missing <ws>/{rel}; rerun init (item ws-harness)" for rel in required(ws)
           if not os.path.exists(os.path.join(ws, rel))]
    return out + _hook_problems(ws) + _target_problems(ws)


def warnings(home, ws):
    out = []
    try:
        paths = trust.ws_targets(ws)
    except ValueError:
        paths = [ws]
    lacking = {}
    for path in paths:
        for kind in trust.ws_kinds(ws, path):
            if trust.state(kind, home, path, strict=True) != "trusted":
                lacking.setdefault(kind, []).append(path)
    if lacking:
        out.append("Missing folder trust records: " + "; ".join(f"{k}: {', '.join(v)}" for k, v in lacking.items())
                   + "; rerun init (item trust)")
    return out


def codex_hook_problem(home, ws):
    if not ws_harness.codex_hook_trusted(home, ws):
        return ("codex has not trusted the <ws> hooks yet: in a terminal run "
                f"{ws_harness.codex_trust_command(ws)}, then choose Trust all (agents never do this)")
