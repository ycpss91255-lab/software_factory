#!/usr/bin/env python3
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))

from path_rules import not_tests  # noqa: E402

USE_BLOCKED_EXIT = 6
OUTDATED_MODES = ("warn", "block")
DEFAULT_OUTDATED = "warn"
CHAIN_ACCOUNTS = ("test_writer", "acceptance", "final_reviewer")
PENDING_HOOK = re.compile(r"待 #(\d+)")
TOKEN_ENV = ("GH_TOKEN", "GITHUB_TOKEN")
SPACE_WARNING = "No herdr space configured. Using --workspace or HERDR_WORKSPACE_ID."


def outdated_mode(cfg):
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
    import tool_paths
    return f"python3 -I {tool_paths.init_tool('init.py')} --ws {ws}{_config_arg(config)}"


def _launch_cmd(ws, config=None):
    import tool_paths
    return f"python3 -I {tool_paths.init_tool('init_launch.py')} --ws {ws}{_config_arg(config)} --herdr"


def _result(ws, blocked, problems, warnings, missing=(), outdated=False, config=None):
    return {"ok": not blocked, "ws": ws, "blocked": blocked, "problems": list(problems), "missing": list(missing),
            "warnings": list(warnings), "outdated": outdated,
            "hint": (f"Finish the setup in the tdd-workflow-init skill; do not fix it from inside tdd-workflow. First view the plan (read-only dry-run): {_init_cmd(ws, config)}; ask the user to run {_init_cmd(ws, config)} in a terminal to enter interactive mode (asks item by item, writes only after you type y at the preview), "
                     f"or run {_launch_cmd(ws, config)} to put that command on the input line of the `init` tab (it does not press Enter) and ask the user to switch to that tab and press Enter; "
                     "the agent must not consent or pass write flags on the user's behalf, and each missing item is answered by the user (#252, #275), never filled in by the agent") if blocked or outdated else ""}


def check(ws, outdated="warn", config=None):
    try:
        return _check(ws, outdated, config)
    except Exception as e:  # noqa: BLE001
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
        if it.name == "herdr-space":
            continue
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
    msgs = [f"The marker's skill version {m['skill_version']} is below the current {cur}, rerun init"] if lag else []
    drifted, notes = (False, []) if "ws-harness" in missing else _harness_drift(ws)
    warnings += notes
    if drifted:
        msgs.append(drifted)
    if "ws-harness" not in missing:
        lacking, disabled = _standard_hooks(ws, config)
        msgs += lacking
        warnings += disabled
    for msg in msgs:
        if outdated == "block":
            problems.append(msg + " (config [init] outdated = \"block\", blocking)")
        else:
            warnings.append(msg + " (config [init] outdated = \"warn\", warning only)")
    warnings += _agents_md_warnings(ws, m["items"].get("agents-md"), config)
    return _result(ws, bool(problems), problems, warnings, missing, outdated=bool(msgs), config=config)


def _harness_drift(ws, limit=10):
    import ws_harness
    try:
        d = ws_harness.drift(ws)
        if d:
            resolved = os.path.realpath(ws)
            if resolved != ws and ws_harness.drift(resolved) == []:
                return False, []
    except (OSError, UnicodeDecodeError) as e:
        return False, [f"Cannot read the harness install source ({type(e).__name__}: {e}), "
                       "so the <ws> harness content was not compared; rerun init (item ws-harness)"]
    if d is None:
        return False, ["Cannot locate the harness install source (<ws>/.herdr-tracks/app/source.json), "
                       "so the <ws> harness content was not compared; rerun init (item ws-harness)"]
    if not d:
        return False, []
    shown = ", ".join(d[:limit]) + (f" and {len(d) - limit} more" if len(d) > limit else "")
    return f"The <ws> harness differs from its install source ({shown}), rerun init (item ws-harness)", []


def _standard_hooks(ws, config=None):
    import ws_harness
    lacking, disabled = min((ws_harness.hook_status(path) for path in dict.fromkeys((ws, os.path.realpath(ws)))),
                            key=lambda status: len(status[0]))
    if ws_harness.load_grant(ws):
        fix = f"the coordinator runs {_init_cmd(ws, config)} --delegated-upgrade"
    else:
        fix = f"ask the user to run {_init_cmd(ws, config)} in a terminal"
    gaps = [f"Standard hooks are missing: {'; '.join(f'{rel}: {item}' for rel, item in lacking)}. "
            f"To add them, {fix}"] if lacking else []
    return gaps, [f"Standard hook disabled in {ws_harness.GRANT}: {rel}: {item}. Impact: {impact}"
                  for rel, item, impact in disabled]


def _agents_md_warnings(ws, entry, config=None):
    import agents_md
    import target
    if not entry or entry["state"] != "done" or not entry.get("fingerprint"):
        return []
    state, code, fp = agents_md.inspect(target.path(ws))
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


def global_skill_hint(bad):
    import skill_links
    cmds = "; ".join(f"rm -r {skill_links.quote_path(p)}" for p in bad)
    return ("A personal (global) skill takes precedence over the repo skill and is not fixed by rerunning the setup; "
            f"ask the user to confirm there are no custom files inside and remove it: {cmds} "
            "(the preflight never deletes it)")


def pending_hooks(cfg):
    import ws_harness
    pending = []
    for name, note in ws_harness.HOOK_DEPLOYMENTS.items():
        match = PENDING_HOOK.match(note) if isinstance(note, str) else None
        if match:
            pending.append((name, int(match[1])))
    if not pending:
        return [], []
    import lead_io
    import roles
    repo = ((cfg or {}).get("forge") or {}).get("repo")
    lead = roles.resolve_accounts(cfg).get("lead")
    io = lead_io.LeadIO(repo, lead) if repo and lead else None
    problems, warnings, states = [], [], {}
    for name, issue in pending:
        if issue not in states:
            try:
                out = io._try_once(io.gh, "issue", "view", str(issue), "-R", repo, "--json", "state") if io else "{}"
                states[issue] = json.loads(out).get("state")
            except (lead_io.GhError, ValueError, AttributeError):
                states[issue] = None
        if states[issue] == "CLOSED":
            problems.append(f"Hook {name} is still not enabled although #{issue}, which it waits for, is closed (#868)")
        elif states[issue] == "OPEN":
            warnings.append(f"Hook {name} is not enabled yet; it waits for #{issue} (#868)")
        else:
            warnings.append(f"Hook {name} is not enabled yet; could not read whether #{issue}, which it waits for, is closed (#868)")
    return problems, warnings


def gate(ws, cfg, err=None, home=None, env=None, logged_in=None, config=None):
    ws = os.path.expanduser(ws)
    workspace = (cfg or {}).get("workspace", {})
    if not isinstance(workspace, dict) or not isinstance(workspace.get("ws_dir", ""), str):
        raise ValueError("workspace.ws_dir must be a path string")
    ws_dir = workspace.get("ws_dir")
    res = check(ws, outdated_mode(cfg), config)
    init_blocked = res["blocked"]
    init_hint = res["hint"]
    hints = [init_hint] if (init_blocked or res["outdated"]) and init_hint else []
    if ws_dir and ws:
        resolved = os.path.realpath(ws)
        configured = os.path.realpath(os.path.expanduser(ws_dir))
        if configured != resolved:
            problem = f"--ws ({resolved}) differs from workspace.ws_dir ({configured})"
            res["workspace_problems"] = [problem]
            res["problems"].append(problem)
            where = os.path.abspath(config) if config else "the config file"
            hints.append(f"Correct workspace.ws_dir in {where} to match --ws.")
            res["blocked"], res["ok"] = True, False
    import skill_links
    home = home or os.path.expanduser("~")
    bad = ["~" + p[len(home):] if p.startswith(home + os.sep) else p for p in skill_links.global_conflicts(home, env)]
    if bad:
        prob = (f"A personal (global) skill has the same name as a repo skill and takes precedence over it: {', '.join(bad)}; "
                "ask the user to remove it (rm -r); the preflight never deletes it")
        res["global_skill_problems"] = [prob]
        res["problems"].append(prob)
        hints.append(global_skill_hint(bad))
        res["blocked"], res["ok"] = True, False
    if os.path.isdir(ws):
        import harness_check
        hprobs = harness_check.problems(ws)
        if hprobs:
            res["harness_problems"] = hprobs
            res["problems"] += hprobs
            if not init_hint or init_hint not in hints:
                hints.append(init_hint or _result(ws, True, [], [], config=config)["hint"])
            res["blocked"], res["ok"] = True, False
        res["warnings"] += harness_check.warnings(home, ws)
        problem = harness_check.codex_hook_problem(home, ws)
        if problem:
            import roles
            chain = roles.load_chain(cfg, ws)
            if "codex" in roles.load_roles(cfg).values() or "codex" in chain.values() or "codex" in chain["test_writers"]:
                res["hook_problem"] = problem
                res["problems"].append(problem)
                hints.append(problem)
                res["blocked"], res["ok"] = True, False
            else:
                res["warnings"].append(problem)
    try:
        dirs = not_tests(cfg)
        if dirs:
            res["not_tests"] = dirs
    except ValueError as exc:
        res["path_problems"] = [str(exc)]
        res["problems"].append(str(exc))
        hints.append(str(exc))
        res["blocked"], res["ok"] = True, False
    accounts = account_problems(cfg, logged_in)
    if accounts:
        res["account_problems"] = accounts
        res["problems"] += accounts
        hints.append(accounts_hint(cfg, config))
        res["blocked"], res["ok"] = True, False
    inactive, waiting = pending_hooks(cfg)
    res["warnings"] += waiting
    if inactive:
        res["activation_problems"] = inactive
        res["problems"] += inactive
        hints.append("Enable the hook in the product's HOOK_DEPLOYMENTS and upgrade the workspace, or reopen the issue it waits for.")
        res["blocked"], res["ok"] = True, False
    if res["blocked"]:
        res["hint"] = " ".join(hints)
    for w in res["warnings"]:
        print(f"Warning: {w}. {init_hint}", file=err or sys.stderr)
    if not res["blocked"]:
        import herdr_space
        import roles
        warning = roles.coordinator_name_warning(cfg, ws)
        if warning:
            res["warnings"].append(warning)
            print(f"Warning: {warning}", file=err or sys.stderr)
        try:
            wid = herdr_space.configured_id(ws)
        except (OSError, ValueError) as exc:
            res["blocked"], res["ok"] = True, False
            res["problems"].append(str(exc))
            res["hint"] = f"Check herdr_space.json and rerun init: {_init_cmd(ws, config)}"
        else:
            if wid:
                res["herdr_workspace_id"] = wid
            else:
                res["warnings"].append(SPACE_WARNING)
    return (USE_BLOCKED_EXIT if res["blocked"] else None), res


def warn_space_fallback(pre):
    if SPACE_WARNING in pre["warnings"]:
        print(f"Warning: {SPACE_WARNING}", file=sys.stderr)


def blocked_payload(res):
    gprobs = res.get("global_skill_problems") or []
    aprobs = res.get("account_problems") or []
    hprobs = res.get("harness_problems") or []
    wprobs = res.get("workspace_problems") or []
    hook = bool(res.get("hook_problem"))
    has_init = (len(res["problems"]) > len(gprobs) + len(aprobs) + len(hprobs) + len(wprobs)
                + len(res.get("path_problems", [])) + len(res.get("activation_problems", [])) + hook)
    parts = []
    if res.get("activation_problems"):
        parts.append("a hook is still not enabled")
    if hook:
        parts.append("codex hooks need trust")
    if has_init:
        parts.append("init is not finished")
    if res.get("path_problems"):
        parts.append("invalid test.not_tests")
    if wprobs:
        parts.append("workspace paths differ")
    if gprobs:
        parts.append("personal (global) skill conflicts with a repo skill")
    if hprobs:
        parts.append("the <ws> harness is missing or broken")
    if aprobs:
        parts.append("account settings are incomplete")
    prefix = "; ".join(parts) or "init is not finished"
    return {"ok": False, "status": "init-incomplete", "error": prefix + "; not starting the issue team: " + "; ".join(res["problems"]),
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
    except (OSError, ValueError) as e:
        print(json.dumps({"error": f"Config file error: {e}"}, ensure_ascii=False))
        return 1
    print(json.dumps(blocked_payload(res) if rc else res, ensure_ascii=False))
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
