#!/usr/bin/env python3
"""init framework (#250): item registry, dry-run by default, write only with consent, idempotent, <ws>/.herdr-tracks/init.json marker.

Items are plugged into the registry: init.register(init.Item(name, version, check, question, apply)).
  check(ctx) -> init.Status(state, detail, diff)    state is done/missing/conflict; read-only, must not write
  question                                         guiding question text (shown by dry-run); items with questions (guided.Question) are asked one by one in a TTY by init/guided.py, init never answers for the user
  apply(ctx)                                       called only when state is missing and the user consented; writes under ws must go through ctx.write_text
Where the hard rules are enforced:
  - consent: writes happen only when consent is True; run, apply_item, Context.write_text and write_marker each check it on their own
  - location: ensure_outside_git runs at the entry of run and on every write_text call; a target inside a git work tree or outside ws is refused
    (the only thing that goes into a repo through a PR is the template item, which writes .github on a work branch via init_templates, not through write_text)

Usage: init.py --ws <ws> [--only ITEM] [--json]    run by the user in a TTY: interactive mode (#275; consent can only come from terminal input)
       init.py --ws <ws> --apply --yes             kept for non-interactive scripts (CI, automation) only; always refused in a HERDR_TRACKS_AGENT environment
Without a TTY (stdin or stdout is not a TTY): dry-run only, with a list of pending answers. Limit: someone who deliberately sets up a fake TTY cannot be stopped; real isolation is the docker sandbox (#154)
Exit codes: 0 success (including a dry-run with nothing missing); 1 an item failed to write; 2 refused or error (flags or interaction in an agent environment, no consent, ws inside git, ws missing, unknown item);
        3 items are still missing (pending-answer list without a TTY, or skipped/declined after interaction)
"""
import argparse
import dataclasses
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from typing import Callable, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python3 -I does not include the script directory
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))  # shared code (#287)
if __name__ == "__main__":             # when run as a script, make init_items' `import init` get this same module and registry
    sys.modules.setdefault("init", sys.modules[__name__])


from init_contract import (SCHEMA, STATES, compare_versions, load_marker, marker_path, skill_version,  # noqa: E402,F401
                           _entry_problem, _vkey)


class InitError(Exception):
    pass


class ConsentRequired(InitError):
    pass


class UnsafeLocation(InitError):
    pass


@dataclasses.dataclass
class Status:
    state: str
    detail: str = ""
    diff: str = ""


@dataclasses.dataclass
class Item:
    name: str
    version: int
    check: Callable
    question: str
    apply: Callable
    writes_repo: bool = False
    questions: tuple = ()      # guided questions (guided.Question; #252): non-empty means the answers can only come from the user in a TTY; init never answers for them
    explicit_consent: bool = False   # high-risk consent (#290): when true, interactive mode does not accept the Enter default (only typed input); default false
    interactive_only: bool = False   # applied only from interactive mode (#281): run never applies it unless interact passes it in apply_only, so --apply --yes refuses it; default false


REGISTRY = []
NAME_RX = re.compile(r"^[a-z][a-z0-9_-]*$")


@dataclasses.dataclass
class Context:
    """Environment passed to an item's check/apply: ws, HOME, options."""
    ws: str
    home: str
    consent: Optional[bool] = None
    options: dict = dataclasses.field(default_factory=dict)


EXIT_PENDING = 3       # dry-run without a TTY, or items still missing after interaction (the user needs to answer)
CONSENT_HELP = ("init: no user consent, refusing to write anything. Reason: writing requires explicit user consent. "
                "Example fix: the user runs python3 herdr-tracks/init/init.py --ws <ws> in a terminal to enter interactive mode; only non-interactive scripts (CI, automation) use --apply --yes")
AGENT_FLAG_HELP = ("init: refusing --apply/--yes: HERDR_TRACKS_AGENT detected (agent environment). Reason: consent to write can only be typed by the user in a terminal (TTY); "
                   "a flag can be passed by any process, so it does not count as consent; --apply --yes is kept for non-interactive scripts (CI, automation) only. "
                   "Example fix: ask the user to run python3 -I herdr-tracks/init/init.py --ws <ws> (interactive mode) in a terminal; an agent may only run a dry-run without --apply (without a TTY, or with --json) to view the plan")


def require_consent(consent):
    """The only consent check: only the boolean True counts. None, False, an empty string, "y", 1 and so on are all refused."""
    if consent is not True:
        raise ConsentRequired(CONSENT_HELP)


def _atomic_write(path, text):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".init-")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def _write_text(self, path, text, overwrite=False):
    """The only entry for an item to write a file under ws: verify consent first; by default do not overwrite an existing file."""
    require_consent(self.consent)
    root = os.path.realpath(self.ws)
    real = os.path.realpath(path)
    if real != root and not real.startswith(root.rstrip(os.sep) + os.sep):
        raise InitError(f"Refusing to write {path}: not under ws ({self.ws}). The skill's settings and state live only under <ws>")
    ensure_outside_git(path)
    if os.path.exists(path) and not overwrite:
        raise InitError(f"{path} already exists, not overwriting (idempotent: only fill in what is missing)")
    _atomic_write(path, text)
    return path


Context.write_text = _write_text


def apply_item(item, ctx):
    """The only entry for running an item's write action: verify consent first, then call item.apply."""
    require_consent(ctx.consent)
    return item.apply(ctx)


def register(item, registry=None):
    """Plug an item into the registry (the global REGISTRY by default; tests may pass their own list). Duplicate names or incomplete fields are always refused."""
    reg = REGISTRY if registry is None else registry
    if not isinstance(item.name, str) or not NAME_RX.match(item.name):
        raise InitError(f"Item name must be lowercase alphanumerics, - or _ and start with a letter: {item.name!r}")
    if not isinstance(item.version, int) or isinstance(item.version, bool) or item.version < 1:
        raise InitError(f"Item {item.name} needs an integer version >= 1")
    if not callable(item.check) or not callable(item.apply):
        raise InitError(f"Item {item.name} needs callable check and apply")
    if not isinstance(item.question, str) or not item.question.strip():
        raise InitError(f"Item {item.name} needs a guiding question (question)")
    if any(i.name == item.name for i in reg):
        raise InitError(f"Item {item.name} is already registered, not adding it twice")
    if item.questions:
        import guided
        guided.validate_questions(item.questions, [q for i in reg for q in i.questions])
    reg.append(item)
    return item


_builtin_loaded = []


def _ensure_builtin():
    """On first use of the global registry, load the items from init_items.PROVIDERS; if any item is rejected (for example a duplicate name) the whole batch is discarded and the error is raised."""
    if _builtin_loaded:
        return
    import init_items
    before = len(REGISTRY)
    try:
        for it in init_items.builtin_items():
            register(it)
    except Exception:
        del REGISTRY[before:]
        raise
    _builtin_loaded.append(True)


def reset_registry():
    """Clear the global registry; the next items() call reloads the built-in items (for tests and for reloading PROVIDERS)."""
    REGISTRY.clear()
    _builtin_loaded.clear()


def items(registry=None):
    if registry is None:
        _ensure_builtin()
    return list(REGISTRY if registry is None else registry)


def _git_dir_of(path):
    """If the nearest existing ancestor of path is in a git repo (work tree or inside .git), return the repo's git directory, else None; raise UnsafeLocation when it cannot be determined."""
    probe = os.path.realpath(path)
    while not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["LC_ALL"] = "C"                      # error messages must not depend on the locale, so "not a git repository" can be detected reliably
    try:
        p = subprocess.run(["git", "-c", "safe.directory=*", "-C", probe, "rev-parse", "--absolute-git-dir"],
                           capture_output=True, text=True, env=env)
    except OSError as e:
        raise UnsafeLocation(f"Cannot confirm that {path} is outside a git work tree (git could not run: {e}); refusing to write for safety") from e
    if p.returncode == 0:
        return p.stdout.strip() or "(git)"
    if "not a git repository" in p.stderr:
        return None
    raise UnsafeLocation(f"Cannot confirm that {path} is outside a git work tree (git reported: {p.stderr.strip()[:120]}); refusing to write for safety")


def ensure_outside_git(path):
    """Hard-rule enforcement: the skill's settings, policy files, hook scripts and state must not enter repo history; refuse when the target is in any git work tree."""
    gd = _git_dir_of(path)
    if gd is not None:
        raise UnsafeLocation(
            f"Refusing to write {path}: it is inside a git work tree ({gd}). Reason: the skill's settings, policy files, hook scripts and state always live under <ws>, not in repo history. "
            "Example fix: point --ws at a folder that is not in any git repo, for example python3 herdr-tracks/init/init.py --ws ~/work/demo_ws")


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _next_marker(prev, rows, now):
    """Compute the next marker content from this run's item states (without updated_at). Unchanged items keep their original completion time so the file is not rewritten every time."""
    items = dict(prev["items"])                  # items not checked this time keep their previous record
    for r in rows:
        old = prev["items"].get(r["name"])
        if r["state"] == "done":
            same = old and old["state"] == "done" and old["version"] == r["version"]
            done_at = old["completed_at"] if same else now
        else:
            done_at = None
        items[r["name"]] = {"version": r["version"], "state": r["state"], "completed_at": done_at}
    return {"schema": SCHEMA, "skill_version": skill_version(), "items": items}


def _marker_changed(prev, nxt):
    return prev["status"] != "ok" or bool(prev["problems"]) or prev["skill_version"] != nxt["skill_version"] \
        or prev["items"] != nxt["items"]


def write_marker(ctx, marker, now=None):
    """Write init.json (through the consent and location checked write path); a corrupt file is first backed up as init.json.corrupt-<time>, never overwritten directly."""
    require_consent(ctx.consent)
    path = marker_path(ctx.ws)
    prev = load_marker(ctx.ws)
    now = now or _now()
    if prev["status"] == "corrupt":
        stamp = re.sub(r"\D", "", now)
        bak, n = f"{path}.corrupt-{stamp}", 1
        while os.path.exists(bak):
            n += 1
            bak = f"{path}.corrupt-{stamp}-{n}"
        with open(path, "rb") as f:
            raw = f.read()
        ctx.write_text(bak, raw.decode("utf-8", errors="replace"))
    body = dict(marker, updated_at=now)
    ctx.write_text(path, json.dumps(body, ensure_ascii=False, indent=2) + "\n", overwrite=True)


def evaluate(item, ctx):
    """Run the item's check; an exception or an unknown state is always treated as conflict, never as done."""
    try:
        st = item.check(ctx)
        if not isinstance(st, Status) or st.state not in STATES:
            raise ValueError(f"check returned an unknown state: {getattr(st, 'state', st)!r}")
    except Exception as e:  # noqa: BLE001  checks are implemented by individual issues; any failure must be blocked as non-done
        return Status("conflict", f"Check failed: {e}")
    return st


ACTION = {"done": "skip", "missing": "write", "conflict": "manual"}


def _action(item, st):
    """When an item with guided questions is missing, init does not write it (init has no user answers); guided.py asks the questions instead."""
    return "ask" if st.state == "missing" and item.questions else ACTION[st.state]


def _row(item, st):
    return {"name": item.name, "version": item.version, "state": st.state, "detail": st.detail, "diff": st.diff,
            "question": item.question, "action": _action(item, st)}


def run(ws, dry_run=True, consent=None, registry=None, home=None, options=None, only=None, now=None, apply_only=None):
    ws = os.path.abspath(ws)
    if not os.path.isdir(ws):
        raise InitError(f"ws does not exist: {ws} (init does not create ws itself)")
    if not dry_run:
        require_consent(consent)   # refuse before doing anything when there is no consent
    ensure_outside_git(ws)
    chosen = items(registry)
    if only is not None:
        unknown = [n for n in only if n not in {i.name for i in chosen}]
        if unknown:
            raise InitError("Items not found: " + ", ".join(unknown))
        chosen = [i for i in chosen if i.name in only]
    ctx = Context(ws, home or os.path.expanduser("~"), consent, dict(options or {}))
    rows = [_row(i, evaluate(i, ctx)) for i in chosen]
    now = now or _now()
    prev = load_marker(ws)
    plan = {"applied": False, "ws": ws, "items": rows, "skill_version": skill_version(),
            "marker": {"path": prev["path"], "status": prev["status"], "reason": prev["reason"],
                       "problems": prev["problems"], "changed": False, "written": False}}
    if dry_run:
        plan["marker"]["changed"] = _marker_changed(prev, _next_marker(prev, rows, now))
        return plan
    require_consent(consent)
    plan["applied"], plan["failed"] = True, False
    for item, row in zip(chosen, rows):
        if row["state"] != "missing" or item.questions:
            continue
        if item.interactive_only and apply_only is None:     # --apply --yes and plain run(consent=True): the flags are not consent for this item
            row["action"], row["detail"] = "refused", ("Not applied: this item is applied only in init interactive mode (the user types the answer in a terminal); "
                                                       "--apply --yes and non-interactive runs never apply it. " + row["detail"])
            continue
        if apply_only is not None and item.name not in apply_only:    # interactive mode: items the user skipped or declined stay missing
            row["action"] = "declined"
            continue
        try:
            apply_item(item, ctx)
            row["action"] = "applied"
        except ConsentRequired:
            raise
        except Exception as e:  # noqa: BLE001  one failed item does not affect the others, but it must be reported
            row["action"], row["detail"], plan["failed"] = "failed", f"Write failed: {e}", True
        st = evaluate(item, ctx)
        row["state"], row["diff"] = st.state, st.diff
        if row["action"] == "applied":
            row["detail"] = st.detail
    nxt = _next_marker(prev, rows, now)
    plan["marker"]["changed"] = _marker_changed(prev, nxt)
    if plan["marker"]["changed"]:
        write_marker(ctx, nxt, now)
        plan["marker"]["written"] = True
    return plan


ICON = {"done": "✓", "missing": "+", "conflict": "!"}
LABEL = {"done": "done", "missing": "missing", "conflict": "conflict (not overwritten, handle it yourself)"}
ACTION_LABEL = {"skip": "skip", "write": "will write (only after the user confirms in interactive mode)", "manual": "not written, handle manually",
                "ask": "not written by init; the user must answer interactively in a terminal (python3 herdr-tracks/init/init.py --ws <ws>)",
                "applied": "written", "failed": "write failed", "declined": "not written (skipped by the user)",
                "refused": "not applied (interactive mode only; the user must answer in a terminal)"}


def render(plan, footer=True):
    lines = [f"Workspace: {plan['ws']} (skill version {plan['skill_version']})"]
    for r in plan["items"]:
        lines.append(f"{ICON[r['state']]} {r['name']} v{r['version']}  {LABEL[r['state']]}  → {ACTION_LABEL[r['action']]}")
        if r["detail"]:
            lines.append(f"    {r['detail']}")
        if r["state"] == "missing" and not plan["applied"]:
            lines.append(f"    Q: {r['question']}")
        if r["diff"]:
            lines += ["    " + ln for ln in r["diff"].splitlines()]
    m = plan["marker"]
    if m["status"] == "corrupt":
        lines.append(f"Marker {m['path']} is corrupt ({m['reason']}); it is not treated as done, and a write will back it up and rebuild it")
    for pr in m["problems"]:
        lines.append(f"The marker has an invalid item record, ignored: {pr}")
    if plan["applied"]:
        if m["written"]:
            lines.append(f"Marker {m['path']} updated")
        elif any(r["action"] == "applied" for r in plan["items"]):
            lines.append("Marker needs no update")
        else:
            lines.append("No changes: all items are done, the marker needs no update")
    elif footer:
        lines.append(f"This is a dry-run; nothing was written. {'The marker would be updated. ' if m['changed'] else ''}"
                     "Ask the user to run python3 herdr-tracks/init/init.py --ws <ws> in a terminal to enter interactive mode (asks item by item, writes only after you type y at the preview)")
    return "\n".join(lines)


CHOICES = {"y": "y", "yes": "y", "n": "n", "no": "n", "s": "s", "skip": "s", "/skip": "s"}


def _is_tty(inp):
    return hasattr(inp, "isatty") and inp.isatty()


def _choose(item, inp, out):
    """Ask one item y/n/skip; returns y, n or s. For a normal item, just pressing Enter equals y (#290; only for TTY input);
    for explicit_consent items, or non-TTY input, Enter is not consent; any other input is not consent and is asked again; EOF counts as skip."""
    enter_ok = _is_tty(inp) and not item.explicit_consent
    hint = "[Y/n/s]" if enter_ok else "[y/n/s]"
    out.write(f"\n[{item.name}] {item.question}\n  y = agree / n = no / s = skip (the item stays missing); {'just press Enter to mean y' if enter_ok else 'must be typed by hand, Enter is not consent'}\n")
    while True:
        out.write(f"  {hint} > ")
        out.flush()
        line = inp.readline()
        if line == "":
            return "s"
        if enter_ok and line.strip() == "":
            return "y"
        c = CHOICES.get(line.strip().lower())
        if c:
            return c
        out.write(f"  Please enter y, n or s ({'Enter means y' if enter_ok else 'Enter is not consent'})\n")


def _preview(out, plan, items, answers, ws):
    import guided
    out.write("\nWill write:\n")
    by = {r["name"]: r for r in plan["items"]}
    for it in items:
        r = by[it.name]
        out.write(f"  [{it.name}] {r['detail']}\n")
        for ln in r["diff"].splitlines():
            out.write(f"      {ln}\n")
    for q, v in answers:
        out.write(f"  {guided.settings_path(ws, q.key)}  ←  {v}\n")
    out.write(f"  {marker_path(ws)}  <-  update item states (skipped items are recorded as missing)\n")


def interact(ws, inp, out, home=None, registry=None, only=None, env=None, options=None, now=None):
    """Interactive mode (#275): consent can only come from TTY input. Agent environments and non-TTY input are always refused (before any read or write).
    Flow: show the whole plan -> ask each item y/n/skip (guided questions are asked one by one, reusing guided's validation and re-asking) -> preview write locations and contents -> write only after y.
    Returns {plan, approved, answered, skipped, written, code}; code: 0 all done, 1 an item failed to write, 3 items still missing."""
    import guided
    if guided.is_agent(env):
        raise guided.AgentRefused(
            f"Refusing interaction: {guided.AGENT_ENV} detected (agent environment). Reason: consent to write can only be typed by the user in a terminal (TTY); the agent must not answer for the user or apply defaults. "
            f"Example fix: ask the user to run {interactive_command(ws)} in a terminal (an agent may only run a dry-run without --apply, without a TTY or with --json, to view the plan)")
    if not (hasattr(inp, "isatty") and inp.isatty()):
        raise guided.NotInteractive(
            "Refusing interaction: input is not a TTY. Reason: consent can only be typed by the user in a terminal; pipes, files and agents cannot answer for the user. "
            f"Example fix: ask the user to run {interactive_command(ws)} in a terminal")
    ws = os.path.abspath(ws)
    home = home or os.path.expanduser("~")
    plan = run(ws, dry_run=True, registry=registry, home=home, options=options, only=only, now=now)
    out.write(render(plan, footer=False) + "\n")
    by_name = {i.name: i for i in items(registry)}
    approved, answers, skipped = [], [], []
    for row in plan["items"]:
        if row["state"] != "missing":
            continue
        item = by_name[row["name"]]
        if item.questions:
            out.write(f"\n[{item.name}] {item.question}\n")
            for q in item.questions:
                if guided._load(ws, q)[0] != "absent":
                    continue
                v = guided._ask_one(q, inp, out, None if item.explicit_consent else guided.default_for(q, ws))
                if v is guided.SKIPPED:
                    skipped.append(item.name)
                else:
                    answers.append((q, v))
        elif _choose(item, inp, out) == "y":
            approved.append(item)
        else:
            skipped.append(item.name)
    pending = bool(skipped)
    marker_only = not approved and not answers and not pending and plan["marker"]["changed"]
    res = {"plan": plan, "approved": [i.name for i in approved], "answered": [q.id for q, _ in answers],
           "skipped": sorted(set(skipped)), "written": False}
    if approved or answers or marker_only:
        _preview(out, plan, approved, answers, ws)
        out.write("Write these changes? [Y/n] (just press Enter to mean y) ")
        out.flush()
        raw = inp.readline()
        answer = raw.strip().lower()
        out.write("\n")
        if raw != "" and answer in ("", "y", "yes"):        # EOF (raw is the empty string) is not consent; only a bare Enter ("\n") means y
            options = dict(options or {}, interactive=True)       # only this path (TTY, not an agent) marks the run interactive, which interactive-only items require
            ctx = Context(ws, home, True, options)
            if answers:
                guided.write_answers(ctx, answers)
            res["plan"] = run(ws, dry_run=False, consent=True, registry=registry, home=home, options=options, only=only,
                              now=now, apply_only={i.name for i in approved})
            res["written"] = True
            out.write(render(res["plan"]) + "\n")
    final = res["plan"]
    if final.get("failed"):
        res["code"] = 1
    else:
        res["code"] = 3 if any(r["state"] == "missing" for r in final["items"]) else 0
    return res


def interactive_command(ws):
    return f"python3 -I herdr-tracks/init/init.py --ws {ws}"


def _pending_rows(ws, home, only):
    import guided
    its = [i for i in items() if only is None or i.name in only]
    return guided.pending_list(ws, home, its)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="init: check and set up a herdr-tracks workspace item by item. The user runs it directly in a terminal (TTY) without flags to enter interactive mode: it shows the plan, asks item by item, "
                    "and writes only after you type y at the preview. Without a TTY it only dry-runs and lists the pending answers (exit code 3).",
        allow_abbrev=False)     # flag abbreviations (--app, --ye) are not recognized, so the policy's string match can block --apply and --yes (#275)
    ap.add_argument("--ws", required=True, help="<name>_ws workspace root (must exist and not be inside any git work tree)")
    ap.add_argument("--apply", action="store_true", help="for non-interactive scripts (CI, automation): write (still needs --yes); always refused in a HERDR_TRACKS_AGENT environment")
    ap.add_argument("--yes", action="store_true", help="for non-interactive scripts (CI, automation): explicitly consent to writing; always refused in a HERDR_TRACKS_AGENT environment")
    ap.add_argument("--only", action="append", help="process only this item (repeatable)")
    ap.add_argument("--home", default=os.path.expanduser("~"), help="home directory that holds the agents' trust settings")
    ap.add_argument("--base", help="default branch of src (for the template item; defaults to origin/HEAD)")
    ap.add_argument("--config", help="herdr-tracks config file; some questions look up a suggested default by querying the repo read-only, and the account comes from [forge.accounts] (without it nothing is queried and no default is offered)")
    ap.add_argument("--json", action="store_true", help="print JSON (does not enter interactive mode)")
    a = ap.parse_args(argv)
    if a.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(a.config)
    import guided
    if (a.apply or a.yes) and guided.is_agent():
        print(AGENT_FLAG_HELP.replace("<ws>", os.path.abspath(a.ws)), file=sys.stderr)
        return 2
    if a.apply and not a.yes:
        print(CONSENT_HELP, file=sys.stderr)
        return 2
    options = {"base": a.base} if a.base else None
    try:
        if a.apply and a.yes:     # non-interactive script path: the flags are the consent; agent environments were already refused above
            plan = run(a.ws, dry_run=False, consent=True, home=a.home, options=options, only=a.only)
            print(json.dumps(plan, ensure_ascii=False) if a.json else render(plan))
            return 1 if plan.get("failed") else 0
        if sys.stdin.isatty() and sys.stdout.isatty() and not a.json:
            res = interact(a.ws, sys.stdin, sys.stdout, home=a.home, only=a.only, options=options)
            return res["code"]
        plan = run(a.ws, dry_run=True, home=a.home, options=options, only=a.only)
        rows = _pending_rows(plan["ws"], a.home, a.only)
        code = EXIT_PENDING if any(r["state"] == "missing" for r in plan["items"]) else 0
    except InitError as e:
        print(f"init: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(dict(plan, pending=rows, exit_code=code, answer_with=interactive_command(plan["ws"])), ensure_ascii=False))
    else:
        text = render(plan)
        if rows:
            text += "\n\n" + guided.render_pending(plan["ws"], rows, interactive_command(plan["ws"]))
        print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
