#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))

USE_BLOCKED_EXIT = 6
OUTDATED_MODES = ("warn", "block")
DEFAULT_OUTDATED = "warn"
CHAIN_ACCOUNTS = ("test_writer", "acceptance", "final_reviewer")
TOKEN_ENV = ("GH_TOKEN", "GITHUB_TOKEN")


def outdated_mode(cfg):
    sec = (cfg or {}).get("init", {})
    if not isinstance(sec, dict):
        raise ValueError("[init] must be a table")
    v = sec.get("outdated", DEFAULT_OUTDATED)
    if v not in OUTDATED_MODES:
        raise ValueError(f"[init] outdated must be {' or '.join(OUTDATED_MODES)}: {v!r}")
    return v


def _init_cmd(ws):
    return f"python3 herdr-tracks/init/init.py --ws {ws}"


def _launch_cmd(ws):
    return f"python3 -I herdr-tracks/init/init_launch.py --ws {ws} --herdr"


def _result(ws, blocked, problems, warnings, missing=(), outdated=False):
    return {"ok": not blocked, "ws": ws, "blocked": blocked, "problems": list(problems), "missing": list(missing),
            "warnings": list(warnings), "outdated": outdated,
            "hint": (f"Finish the setup in the tdd-workflow-init skill; do not fix it from inside tdd-workflow. First view the plan (read-only dry-run): {_init_cmd(ws)}; ask the user to run {_init_cmd(ws)} in a terminal to enter interactive mode (asks item by item, writes only after you type y at the preview), "
                     f"or run {_launch_cmd(ws)} to put that command on the input line of the `init` tab (it does not press Enter) and ask the user to switch to that tab and press Enter; "
                     "the agent must not consent or pass write flags on the user's behalf, and each missing item is answered by the user (#252, #275), never filled in by the agent") if blocked or outdated else ""}


def check(ws, outdated="warn"):
    try:
        return _check(ws, outdated)
    except Exception as e:  # noqa: BLE001
        return _result(ws, True, [f"The preflight could not complete, treating init as not finished: {type(e).__name__}: {e}"], [])


def _check(ws, outdated):
    import init_contract as contract
    if outdated not in OUTDATED_MODES:
        raise ValueError(f"outdated must be {' or '.join(OUTDATED_MODES)}")
    if not isinstance(ws, str) or not os.path.isdir(ws):
        return _result(ws, True, [f"ws does not exist: {ws}"], [])
    m = contract.load_marker(ws)
    if m["status"] == "absent":
        return _result(ws, True, [f"init marker does not exist: {m['path']}. Run init first"], [])
    if m["status"] != "ok":
        return _result(ws, True, [f"init marker is corrupt ({m['reason']}), treating init as not finished: {m['path']}"], [])
    problems, missing = [f"Invalid item record in the marker: {p}" for p in m["problems"]], []
    for it in contract.items():
        e = m["items"].get(it.name)
        if e is None:
            missing.append(it.name)
            problems.append(f"Item {it.name}: not in the marker (init has not run)")
        elif e["state"] != "done":
            missing.append(it.name)
            problems.append(f"Item {it.name}: state is {e['state']}, not done")
        elif e["version"] < it.version:
            missing.append(it.name)
            problems.append(f"Item {it.name}: marker version v{e['version']} is below the current v{it.version}, rerun init")
    cur = contract.skill_version()
    cmp = contract.compare_versions(m["skill_version"], cur)
    if cmp is None:
        problems.append(f"Cannot compare versions (marker {m['skill_version']!r}, current {cur!r}), treating init as not finished")
        return _result(ws, True, problems, [], missing)
    lag = cmp < 0
    warnings = []
    if lag:
        msg = f"The marker's skill version {m['skill_version']} is below the current {cur}, rerun init"
        if outdated == "block":
            problems.append(msg + " (config [init] outdated = \"block\", blocking)")
        else:
            warnings.append(msg + " (config [init] outdated = \"warn\", warning only)")
    warnings += _agents_md_warnings(ws, m["items"].get("agents-md"))
    return _result(ws, bool(problems), problems, warnings, missing, outdated=lag)


def _agents_md_warnings(ws, entry):
    import agents_md
    if not entry or entry["state"] != "done" or not entry.get("fingerprint"):
        return []
    state, code, fp = agents_md.inspect(os.path.join(ws, "src"))
    if state != "done":
        return [f"src/AGENTS.md no longer passes the layout check ({code}) since init confirmed it; "
                f"fix it by PR, then rerun init to reconfirm: {_init_cmd(ws)} (warning only)"]
    if fp != entry["fingerprint"]:
        return [f"src/AGENTS.md changed since init confirmed it (recorded {entry['fingerprint'][:19]}..., now {fp[:19]}...); "
                f"review the new principles, then rerun init to reconfirm: {_init_cmd(ws)} (warning only)"]
    return []


def gh_logged_in(acct, host):
    env = {k: v for k, v in os.environ.items() if k not in TOKEN_ENV}
    try:
        p = subprocess.run(["gh", "auth", "token", "--user", acct, "--hostname", host], capture_output=True, text=True,
                           env=env, stdin=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0 and bool(p.stdout.strip())


def account_problems(cfg, logged_in=None):
    import roles
    accts = roles.resolve_accounts(cfg)
    host = ((cfg or {}).get("forge") or {}).get("host", "github.com")
    problems = []
    missing = [r for r in CHAIN_ACCOUNTS if not accts.get(r)]
    if missing:
        problems.append(f"[forge.accounts] is missing the TDD chain account(s) {', '.join(missing)} (#432); "
                        "set each to a GitHub account different from builder (final_reviewer also different from lead)")
    for a, b, who in roles.check_separation(cfg):
        problems.append(f"Opposed roles share one account: {a} and {b} both use {who} (#314, #414); give them different accounts")
    if logged_in is not None:
        for r in CHAIN_ACCOUNTS:
            if accts.get(r) and not logged_in(accts[r], host):
                problems.append(f"Account {accts[r]} ({r}) is not logged in to gh on {host} (#432); "
                                f"ask the user to run gh auth login --hostname {host} for it")
    return problems


def gate(ws, cfg, err=None, home=None, env=None, logged_in=None):
    res = check(ws, outdated_mode(cfg))
    import skill_links
    home = home or os.path.expanduser("~")
    bad = ["~" + p[len(home):] if p.startswith(home + os.sep) else p for p in skill_links.global_conflicts(home, env)]
    if bad:
        res["problems"].append(f"A personal (global) skill has the same name as a repo skill and takes precedence over it: {', '.join(bad)}; "
                               "ask the user to remove it (rm -r); the preflight never deletes it")
        res["blocked"], res["ok"] = True, False
    accounts = account_problems(cfg, logged_in)
    if accounts:
        res["problems"] += accounts
        res["blocked"], res["ok"] = True, False
    for w in res["warnings"]:
        print(f"Warning: {w}. {res['hint']}", file=err or sys.stderr)
    return (USE_BLOCKED_EXIT if res["blocked"] else None), res


def blocked_payload(res):
    return {"status": "init-incomplete", "error": "init is not finished; not starting the issue team: " + "; ".join(res["problems"]),
            "missing": res["missing"], "problems": res["problems"], "hint": res["hint"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description="use preflight: read-only check of <ws>/.herdr-tracks/init.json (#251)")
    ap.add_argument("--ws", required=True)
    ap.add_argument("--config", help="config file (reads [init] outdated); defaults to warn when not given")
    a = ap.parse_args(argv)
    cfg = {}
    try:
        if a.config:
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
        rc, res = gate(a.ws, cfg, logged_in=gh_logged_in)
    except (OSError, ValueError) as e:
        print(json.dumps({"error": f"Config file error: {e}"}, ensure_ascii=False))
        return 1
    print(json.dumps(blocked_payload(res) if rc else res, ensure_ascii=False))
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
