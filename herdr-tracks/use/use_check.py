#!/usr/bin/env python3
"""use preflight (#251): before the issue team starts, read only <ws>/.herdr-tracks/init.json; if init is not finished, stop and list what is missing.

Separate from preflight.py: this runs no item's check (it does not look at trust, templates, accounts or remotes) and trusts only the marker init wrote;
whether the marker matches the real environment is the job of init.py (dry-run) and preflight.py, not repeated in the use preflight.
The one exception (#333): it reads <ws>/src/AGENTS.md and compares its fingerprint with the one init recorded for the agents-md item;
a change, or a file that no longer passes the layout rules, is only a warning (never blocks) asking the user to review it and rerun init.
It also blocks when a personal skill (~/.claude/skills, or $CLAUDE_CONFIG_DIR/skills) has the same name as a repo skill (#388):
personal skills take precedence over the repo's .claude/skills, so a leftover copy would hide the branch version.
Read-only throughout: it writes no marker, backs up no corrupt marker, and creates no file or folder.

fail-closed: unreadable, unparsable, a registry that fails to load, or a version string that cannot be compared are all treated as not finished.
There is no skip flag or environment variable; the only way through is a complete marker with every item done.
lead_run.py and coordinator.py dispatch call the same gate() at startup, and this is the single place that decides.

Config file (the same --config shared with lead_run and coordinator):
  [init]
  outdated = "warn"   # the marker's skill version is below the current herdr-tracks/VERSION: warn (default, only warns) or block (blocks)

Exit codes: returns None to let through (a version-behind warning goes to stderr); returns 6 (USE_BLOCKED_EXIT) to block; a bad config file raises ValueError, which the entry point turns into 1.
Usage: python3 -I use_check.py --ws <ws> [--config <config file>]    when run on its own the exit code is 0 to let through, 6 to block, 1 for a config file error.
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python3 -I does not include the script directory
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))  # shared code (#287)

USE_BLOCKED_EXIT = 6
OUTDATED_MODES = ("warn", "block")
DEFAULT_OUTDATED = "warn"
CHAIN_ACCOUNTS = ("test_writer", "acceptance", "final_reviewer")
TOKEN_ENV = ("GH_TOKEN", "GITHUB_TOKEN")


def outdated_mode(cfg):
    """Config file [init] outdated: warn (default) or block; any other value is a configuration error (raises ValueError, the caller returns exit code 1)."""
    sec = (cfg or {}).get("init", {})
    if not isinstance(sec, dict):
        raise ValueError("[init] must be a table")
    v = sec.get("outdated", DEFAULT_OUTDATED)
    if v not in OUTDATED_MODES:
        raise ValueError(f"[init] outdated must be {' or '.join(OUTDATED_MODES)}: {v!r}")
    return v


def _config_arg(config):
    return f" --config {shlex.quote(os.path.abspath(config))}" if config else ""


def _init_cmd(ws, config=None):
    return f"python3 herdr-tracks/init/init.py --ws {ws}{_config_arg(config)}"


def _launch_cmd(ws, config=None):
    return f"python3 -I herdr-tracks/init/init_launch.py --ws {ws}{_config_arg(config)} --herdr"


def _result(ws, blocked, problems, warnings, missing=(), outdated=False, config=None):
    return {"ok": not blocked, "ws": ws, "blocked": blocked, "problems": list(problems), "missing": list(missing),
            "warnings": list(warnings), "outdated": outdated,
            "hint": (f"Finish the setup in the tdd-workflow-init skill; do not fix it from inside tdd-workflow. First view the plan (read-only dry-run): {_init_cmd(ws, config)}; ask the user to run {_init_cmd(ws, config)} in a terminal to enter interactive mode (asks item by item, writes only after you type y at the preview), "
                     f"or run {_launch_cmd(ws, config)} to put that command on the input line of the `init` tab (it does not press Enter) and ask the user to switch to that tab and press Enter; "
                     "the agent must not consent or pass write flags on the user's behalf, and each missing item is answered by the user (#252, #275), never filled in by the agent") if blocked or outdated else ""}


def check(ws, outdated="warn", config=None):
    """Read-only preflight, returns {ok, blocked, problems, missing, warnings, outdated, hint}; any exception counts as blocked."""
    try:
        return _check(ws, outdated, config)
    except Exception as e:  # noqa: BLE001  fail-closed: an error in the preflight itself must not let it through
        return _result(ws, True, [f"The preflight could not complete, treating init as not finished: {type(e).__name__}: {e}"], [],
                       config=config)


def _check(ws, outdated, config=None):
    import init_contract as contract
    if outdated not in OUTDATED_MODES:
        raise ValueError(f"outdated must be {' or '.join(OUTDATED_MODES)}")
    if not isinstance(ws, str) or not os.path.isdir(ws):
        return _result(ws, True, [f"ws does not exist: {ws}"], [], config=config)
    m = contract.load_marker(ws)
    if m["status"] == "absent":
        return _result(ws, True, [f"init marker does not exist: {m['path']}. Run init first"], [], config=config)
    if m["status"] != "ok":
        return _result(ws, True, [f"init marker is corrupt ({m['reason']}), treating init as not finished: {m['path']}"], [], config=config)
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
        return _result(ws, True, problems, [], missing, config=config)
    lag = cmp < 0
    warnings = []
    if lag:
        msg = f"The marker's skill version {m['skill_version']} is below the current {cur}, rerun init"
        if outdated == "block":
            problems.append(msg + " (config [init] outdated = \"block\", blocking)")
        else:
            warnings.append(msg + " (config [init] outdated = \"warn\", warning only)")
    warnings += _agents_md_warnings(ws, m["items"].get("agents-md"), config)
    return _result(ws, bool(problems), problems, warnings, missing, outdated=lag, config=config)


def _agents_md_warnings(ws, entry, config=None):
    """Non-blocking (#333): compare the current AGENTS.md fingerprint with the one init recorded; no recorded fingerprint means nothing to compare."""
    import agents_md
    if not entry or entry["state"] != "done" or not entry.get("fingerprint"):
        return []
    state, code, fp = agents_md.inspect(os.path.join(ws, "src"))
    if state != "done":
        return [f"src/AGENTS.md no longer passes the layout check ({code}) since init confirmed it; "
                f"fix it by PR, then rerun init to reconfirm: {_init_cmd(ws, config)} (warning only)"]
    if fp != entry["fingerprint"]:
        return [f"src/AGENTS.md changed since init confirmed it (recorded {entry['fingerprint'][:19]}..., now {fp[:19]}...); "
                f"review the new principles, then rerun init to reconfirm: {_init_cmd(ws, config)} (warning only)"]
    return []


def gh_logged_in(acct, host):
    env = {k: v for k, v in os.environ.items() if k not in TOKEN_ENV}
    try:
        p = subprocess.run(["gh", "auth", "token", "--user", acct, "--hostname", host], capture_output=True, text=True,
                           env=env, stdin=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0 and bool(p.stdout.strip())


def missing_accounts(cfg):
    import roles
    accts = roles.resolve_accounts(cfg)
    return [r for r in CHAIN_ACCOUNTS if not accts.get(r)]


def accounts_hint(cfg, config=None):
    where = f" {shlex.quote(os.path.abspath(config))}" if config else ""
    steps = []
    missing = missing_accounts(cfg)
    if missing:
        steps.append(f"add the missing key(s) under [forge.accounts]: {', '.join(missing)} "
                     "(each a GitHub account different from builder; final_reviewer also different from lead)")
    steps.append("keep opposed roles on different accounts in [forge.accounts] and make sure every chain account is logged in to gh")
    return (f"Account problems are fixed in the config file{where}, not by rerunning the setup (it does not set accounts): "
            + "; ".join(steps) + " (#432, #440)")


def account_problems(cfg, logged_in=None):
    import roles
    accts = roles.resolve_accounts(cfg)
    host = ((cfg or {}).get("forge") or {}).get("host", "github.com")
    problems = []
    missing = missing_accounts(cfg)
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


def gate(ws, cfg, err=None, home=None, env=None, logged_in=None, config=None):
    """The single call point for launch entries: returns (None, result) to let through or (exit code, result) to block; warnings are printed to err (stderr by default).
    cfg is the already-parsed config file dict; an [init] configuration error raises ValueError, which the caller reports as a configuration error."""
    res = check(ws, outdated_mode(cfg), config)
    import skill_links   # global same-name skills hide the repo's .claude/skills version (#388): block here too, not only in preflight.py
    home = home or os.path.expanduser("~")
    bad = ["~" + p[len(home):] if p.startswith(home + os.sep) else p for p in skill_links.global_conflicts(home, env)]
    if bad:
        res["problems"].append(f"A personal (global) skill has the same name as a repo skill and takes precedence over it: {', '.join(bad)}; "
                               "ask the user to remove it (rm -r); the preflight never deletes it")
        res["blocked"], res["ok"] = True, False
    init_hint = res["hint"]
    accounts = account_problems(cfg, logged_in)
    if accounts:
        res["account_problems"] = accounts
        res["problems"] += accounts
        res["hint"] = " ".join(h for h in (init_hint, accounts_hint(cfg, config)) if h)
        res["blocked"], res["ok"] = True, False
    for w in res["warnings"]:
        print(f"Warning: {w}. {init_hint}", file=err or sys.stderr)
    return (USE_BLOCKED_EXIT if res["blocked"] else None), res


def blocked_payload(res):
    """JSON printed to stdout when a launch entry is blocked (shared by all entries, fixed format)."""
    only_accounts = bool(res.get("account_problems")) and res["problems"] == res["account_problems"]
    prefix = "account settings are incomplete" if only_accounts else "init is not finished"
    return {"status": "init-incomplete", "error": prefix + "; not starting the issue team: " + "; ".join(res["problems"]),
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
        rc, res = gate(a.ws, cfg, logged_in=gh_logged_in, config=a.config)
    except (OSError, ValueError) as e:       # TOMLDecodeError is a ValueError
        print(json.dumps({"error": f"Config file error: {e}"}, ensure_ascii=False))
        return 1
    print(json.dumps(blocked_payload(res) if rc else res, ensure_ascii=False))
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
