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
import shlex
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
from init_i18n import tr  # noqa: E402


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
    fingerprint: str = ""      # optional content fingerprint of a done item (#333); init records it in the marker entry, the use preflight compares it
    paths: tuple = ()          # optional paths a done item wrote outside ws (#389: trust locations); init records them in the marker entry, preflight compares them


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
    manual_only: bool = False   # fixed only by the user outside init, e.g. a PR into the repo (#333): when missing, init never applies it (run and interactive mode skip it); default false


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


def consent_help():
    """Message for a write without consent (user-facing text comes from the message catalog, #298)."""
    return tr("init.consent_help")


def agent_flag_help(ws, config=None):
    return tr("init.agent_flag_help", command=interactive_command(ws, config))


def require_consent(consent):
    """The only consent check: only the boolean True counts. None, False, an empty string, "y", 1 and so on are all refused."""
    if consent is not True:
        raise ConsentRequired(consent_help())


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
        raise InitError(tr("init.not_under_ws", path=path, ws=self.ws))
    ensure_outside_git(path)
    if os.path.exists(path) and not overwrite:
        raise InitError(tr("init.exists_no_overwrite", path=path))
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
        raise InitError(tr("init.bad_item_name", name=item.name))
    if not isinstance(item.version, int) or isinstance(item.version, bool) or item.version < 1:
        raise InitError(tr("init.bad_item_version", name=item.name))
    if not callable(item.check) or not callable(item.apply):
        raise InitError(tr("init.bad_item_callables", name=item.name))
    if not isinstance(item.question, str) or not item.question.strip():
        raise InitError(tr("init.bad_item_question", name=item.name))
    if any(i.name == item.name for i in reg):
        raise InitError(tr("init.item_registered", name=item.name))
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
        raise UnsafeLocation(tr("init.git_cannot_run", path=path, error=e)) from e
    if p.returncode == 0:
        return p.stdout.strip() or "(git)"
    if "not a git repository" in p.stderr:
        return None
    raise UnsafeLocation(tr("init.git_unclear", path=path, error=p.stderr.strip()[:120]))


def ensure_outside_git(path):
    """Hard-rule enforcement: the skill's settings, policy files, hook scripts and state must not enter repo history; refuse when the target is in any git work tree."""
    gd = _git_dir_of(path)
    if gd is not None:
        raise UnsafeLocation(tr("init.inside_git", path=path, git_dir=gd))


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _next_marker(prev, rows, now):
    """Compute the next marker content from this run's item states (without updated_at). Unchanged items keep their original completion time so the file is not rewritten every time."""
    items = dict(prev["items"])                  # items not checked this time keep their previous record
    for r in rows:
        old = prev["items"].get(r["name"])
        fp = (r.get("fingerprint") or None) if r["state"] == "done" else None
        paths = list(r.get("paths") or ()) if r["state"] == "done" else []
        if r["state"] == "done":
            same = old and old["state"] == "done" and old["version"] == r["version"] and old.get("fingerprint") == fp \
                and old.get("paths", []) == paths
            done_at = old["completed_at"] if same else now
        else:
            done_at = None
        items[r["name"]] = {"version": r["version"], "state": r["state"], "completed_at": done_at}
        if fp:
            items[r["name"]]["fingerprint"] = fp
        if paths:
            items[r["name"]]["paths"] = paths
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
            raise ValueError(tr("init.unknown_state", state=getattr(st, 'state', st)))
    except Exception as e:  # noqa: BLE001  checks are implemented by individual issues; any failure must be blocked as non-done
        return Status("conflict", tr("init.check_failed", error=e))
    return st


ACTION = {"done": "skip", "missing": "write", "conflict": "manual"}


def _action(item, st):
    """When an item with guided questions is missing, init does not write it (init has no user answers); guided.py asks the questions instead.
    A missing manual_only item is left to the user (for example a PR into the repo), so its action is manual."""
    if st.state == "missing" and item.manual_only:
        return "manual"
    return "ask" if st.state == "missing" and item.questions else ACTION[st.state]


def _row(item, st):
    return {"name": item.name, "version": item.version, "state": st.state, "detail": st.detail, "diff": st.diff,
            "question": item.question, "action": _action(item, st), "fingerprint": st.fingerprint,
            "paths": list(st.paths)}


def run(ws, dry_run=True, consent=None, registry=None, home=None, options=None, only=None, now=None, apply_only=None):
    ws = os.path.abspath(ws)
    if not os.path.isdir(ws):
        raise InitError(tr("init.ws_missing", ws=ws))
    if not dry_run:
        require_consent(consent)   # refuse before doing anything when there is no consent
    ensure_outside_git(ws)
    chosen = items(registry)
    if only is not None:
        unknown = [n for n in only if n not in {i.name for i in chosen}]
        if unknown:
            raise InitError(tr("init.items_not_found", names=", ".join(unknown)))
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
        if row["state"] != "missing" or item.questions or item.manual_only:
            continue
        if item.interactive_only and apply_only is None:     # --apply --yes and plain run(consent=True): the flags are not consent for this item
            row["action"], row["detail"] = "refused", tr("init.interactive_only_refused", detail=row["detail"])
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
            row["action"], row["detail"], plan["failed"] = "failed", tr("init.write_failed", error=e), True
        st = evaluate(item, ctx)
        row["state"], row["diff"], row["fingerprint"], row["paths"] = st.state, st.diff, st.fingerprint, list(st.paths)
        if row["action"] == "applied":
            row["detail"] = st.detail
    nxt = _next_marker(prev, rows, now)
    plan["marker"]["changed"] = _marker_changed(prev, nxt)
    if plan["marker"]["changed"]:
        write_marker(ctx, nxt, now)
        plan["marker"]["written"] = True
    return plan


ICON = {"done": "✓", "missing": "+", "conflict": "!"}
LABEL_KEY = {"done": "init.label_done", "missing": "init.label_missing", "conflict": "init.label_conflict"}
ACTION_KEY = {"skip": "init.action_skip", "write": "init.action_write", "manual": "init.action_manual", "ask": "init.action_ask",
              "applied": "init.action_applied", "failed": "init.action_failed", "declined": "init.action_declined",
              "refused": "init.action_refused"}


def render(plan, footer=True):
    lines = [tr("init.workspace", ws=plan['ws'], version=plan['skill_version'])]
    for r in plan["items"]:
        lines.append(f"{ICON[r['state']]} {r['name']} v{r['version']}  {tr(LABEL_KEY[r['state']])}  → {tr(ACTION_KEY[r['action']])}")
        if r["detail"]:
            lines.append(f"    {r['detail']}")
        if r["state"] == "missing" and not plan["applied"]:
            lines.append("    " + tr("init.question", question=r['question']))
        if r["diff"]:
            lines += ["    " + ln for ln in r["diff"].splitlines()]
    m = plan["marker"]
    if m["status"] == "corrupt":
        lines.append(tr("init.marker_corrupt", path=m['path'], reason=m['reason']))
    for pr in m["problems"]:
        lines.append(tr("init.marker_bad_item", problem=pr))
    if plan["applied"]:
        if m["written"]:
            lines.append(tr("init.marker_updated", path=m['path']))
        elif any(r["action"] == "applied" for r in plan["items"]):
            lines.append(tr("init.marker_no_update"))
        else:
            lines.append(tr("init.no_changes"))
    elif footer:
        lines.append(tr("init.dry_run_footer", marker=tr("init.marker_would_update") if m['changed'] else ""))
    return "\n".join(lines)


CHOICES = {"y": "y", "yes": "y", "n": "n", "no": "n", "s": "s", "skip": "s", "/skip": "s"}


def _is_tty(inp):
    return hasattr(inp, "isatty") and inp.isatty()


def _choose(item, inp, out):
    """Ask one item y/n/skip; returns y, n or s. For a normal item, just pressing Enter equals y (#290; only for TTY input);
    for explicit_consent items, or non-TTY input, Enter is not consent; any other input is not consent and is asked again; EOF counts as skip."""
    enter_ok = _is_tty(inp) and not item.explicit_consent
    hint = "[Y/n/s]" if enter_ok else "[y/n/s]"
    enter = tr("init.enter_means_y") if enter_ok else tr("init.enter_typed")
    out.write(f"\n[{item.name}] {item.question}\n  {tr('init.choose_help', enter=enter)}\n")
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
        out.write("  " + tr("init.choose_retry", enter=tr("init.retry_enter_y") if enter_ok else tr("init.retry_enter_typed")) + "\n")


def _preview(out, plan, items, answers, ws):
    import guided
    out.write("\n" + tr("init.will_write") + "\n")
    by = {r["name"]: r for r in plan["items"]}
    for it in items:
        r = by[it.name]
        out.write(f"  [{it.name}] {r['detail']}\n")
        for ln in r["diff"].splitlines():
            out.write(f"      {ln}\n")
    for q, v in answers:
        out.write(f"  {guided.settings_path(ws, q.key)}  ←  {v}\n")
    out.write(f"  {marker_path(ws)}  <-  {tr('init.preview_marker')}\n")


def interact(ws, inp, out, home=None, registry=None, only=None, env=None, options=None, now=None, config=None):
    """Interactive mode (#275): consent can only come from TTY input. Agent environments and non-TTY input are always refused (before any read or write).
    Flow: show the whole plan -> ask each item y/n/skip (guided questions are asked one by one, reusing guided's validation and re-asking) -> preview write locations and contents -> write only after y.
    Returns {plan, approved, answered, skipped, written, code}; code: 0 all done, 1 an item failed to write, 3 items still missing."""
    import guided
    if guided.is_agent(env):
        raise guided.AgentRefused(tr("init.interact_agent", env=guided.AGENT_ENV, command=interactive_command(ws, config)))
    if not (hasattr(inp, "isatty") and inp.isatty()):
        raise guided.NotInteractive(tr("init.interact_not_tty", command=interactive_command(ws, config)))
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
        if item.manual_only:          # init never writes it; the plan above already shows the detail and how to fix it (#333)
            continue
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
        out.write(tr("init.confirm"))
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


def _plan_once(out, plan, ws, bulk, values, risky, excluded, done):
    """Compact plan of the single-confirmation mode (#400): what is written, where and why; done items are only counted;
    conflict and manual items are listed separately with what the user must do, and are not part of "apply all"."""
    import guided
    by = {r["name"]: r for r in plan["items"]}
    out.write(tr("init.workspace", ws=plan["ws"], version=plan["skill_version"]) + "\n")
    m = plan["marker"]
    if m["status"] == "corrupt":
        out.write(tr("init.marker_corrupt", path=m["path"], reason=m["reason"]) + "\n")
    for pr in m["problems"]:
        out.write(tr("init.marker_bad_item", problem=pr) + "\n")
    writes = bool(bulk or values or risky or m["changed"])
    if writes:
        out.write("\n" + tr("init.once_plan") + "\n")
    for it in bulk + risky:
        r = by[it.name]
        out.write(f"  [{it.name}] {r['detail']}\n      {tr('init.once_why', question=it.question)}\n")
        for ln in r["diff"].splitlines():
            out.write(f"      {ln}\n")
        if it in risky:
            out.write("      " + tr("init.once_risky") + "\n")
    for it in values:
        out.write(f"  [{it.name}] {by[it.name]['detail']}\n      {tr('init.once_why', question=it.question)}\n")
        for q in it.questions:
            if guided._load(ws, q)[0] != "absent":
                continue
            d = None if it.explicit_consent else guided.default_for(q, ws)
            if q.explicit_consent or it.explicit_consent:
                line = tr("init.once_typed_value", prompt=q.prompt)
            elif d is not None:
                line = tr("init.once_suggested", prompt=q.prompt, default=d)
            else:
                line = tr("init.once_no_suggestion", prompt=q.prompt)
            out.write(f"      {line}\n      -> {guided.settings_path(ws, q.key)}\n")
    if writes:
        out.write(f"  {marker_path(ws)}  <-  {tr('init.preview_marker')}\n")
    if excluded:
        out.write("\n" + tr("init.once_excluded") + "\n")
        for r in excluded:
            label = tr(LABEL_KEY["conflict"]) if r["state"] == "conflict" else tr("init.action_manual")
            out.write(f"  [{r['name']}] {label}: {r['detail']}\n")
            for ln in r["diff"].splitlines():
                out.write(f"      {ln}\n")
    if done:
        out.write(tr("init.once_done", n=done) + "\n")


def interact_all(ws, inp, out, home=None, registry=None, only=None, env=None, options=None, now=None, config=None):
    """Interactive mode entry (#400): consent can only come from TTY input; agent environments and non-TTY input are refused before any read or write.
    Flow: show the compact plan once -> ask the values (Enter takes the suggestion) and the high-risk items (typed only) in the same round
    -> ask once "Apply all? [y/N]": only y/yes writes; Enter, N, EOF or anything else writes nothing; e switches to the item-by-item flow (interact).
    Returns the same dict and exit codes as interact."""
    import guided
    if guided.is_agent(env):
        raise guided.AgentRefused(tr("init.interact_agent", env=guided.AGENT_ENV, command=interactive_command(ws, config)))
    if not _is_tty(inp):
        raise guided.NotInteractive(tr("init.interact_not_tty", command=interactive_command(ws, config)))
    ws = os.path.abspath(ws)
    home = home or os.path.expanduser("~")
    plan = run(ws, dry_run=True, registry=registry, home=home, options=options, only=only, now=now)
    by_name = {i.name: i for i in items(registry)}
    bulk, values, risky, excluded, done = [], [], [], [], 0
    for row in plan["items"]:
        item = by_name[row["name"]]
        if row["state"] == "done":
            done += 1
        elif row["state"] == "conflict" or item.manual_only:
            excluded.append(row)
        elif item.questions:
            values.append(item)
        elif item.explicit_consent:
            risky.append(item)
        else:
            bulk.append(item)
    _plan_once(out, plan, ws, bulk, values, risky, excluded, done)
    approved, answers, skipped = list(bulk), [], []
    if values or risky:
        out.write("\n" + tr("init.once_answers", skip=guided.SKIP) + "\n")
    for item in values:
        for q in item.questions:
            if guided._load(ws, q)[0] != "absent":
                continue
            v = guided._ask_one(q, inp, out, None if item.explicit_consent else guided.default_for(q, ws))
            if v is guided.SKIPPED:
                skipped.append(item.name)
            else:
                answers.append((q, v))
    for item in risky:
        if _choose(item, inp, out) == "y":
            approved.append(item)
        else:
            skipped.append(item.name)
    marker_only = not approved and not answers and not skipped and plan["marker"]["changed"]
    res = {"plan": plan, "approved": [i.name for i in approved], "answered": [q.id for q, _ in answers],
           "skipped": sorted(set(skipped)), "written": False}
    if approved or answers or marker_only:
        if answers:
            out.write("\n" + tr("init.will_write") + "\n")
            for q, v in answers:
                out.write(f"  {guided.settings_path(ws, q.key)}  ←  {v}\n")
        out.write("\n" + tr("init.once_confirm"))
        out.flush()
        answer = inp.readline().strip().lower()
        out.write("\n")
        if answer == "e":
            out.write(tr("init.once_item_by_item") + "\n")
            return interact(ws, inp, out, home=home, registry=registry, only=only, env=env, options=options, now=now,
                            config=config)
        if answer in ("y", "yes"):
            options = dict(options or {}, interactive=True)       # only this path (TTY, not an agent) marks the run interactive
            ctx = Context(ws, home, True, options)
            if answers:
                guided.write_answers(ctx, answers)
            res["plan"] = run(ws, dry_run=False, consent=True, registry=registry, home=home, options=options, only=only,
                              now=now, apply_only={i.name for i in approved})
            res["written"] = True
            out.write(render(res["plan"]) + "\n")
        else:
            out.write(tr("init.once_nothing") + "\n")
    final = res["plan"]
    if final.get("failed"):
        res["code"] = 1
    else:
        res["code"] = 3 if any(r["state"] == "missing" for r in final["items"]) else 0
    return res


def config_arg(config):
    return f" --config {shlex.quote(os.path.abspath(config))}" if config else ""


def interactive_command(ws, config=None):
    return f"python3 -I herdr-tracks/init/init.py --ws {ws}{config_arg(config)}"


def _pending_rows(ws, home, only):
    import guided
    its = [i for i in items() if only is None or i.name in only]
    return guided.pending_list(ws, home, its)


def preset_config(argv):
    """Set HERDR_TRACKS_CONFIG from --config before any message is built, so --help and argparse errors already use [init] lang (#298)."""
    pre = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    pre.add_argument("--config")
    known, _ = pre.parse_known_args(argv)
    if known.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(known.config)


def main(argv=None):
    preset_config(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description=tr("init.description"),
        allow_abbrev=False)     # flag abbreviations (--app, --ye) are not recognized, so the policy's string match can block --apply and --yes (#275)
    ap.add_argument("--ws", required=True, help=tr("init.help_ws"))
    ap.add_argument("--apply", action="store_true", help=tr("init.help_apply"))
    ap.add_argument("--yes", action="store_true", help=tr("init.help_yes"))
    ap.add_argument("--only", action="append", help=tr("init.help_only"))
    ap.add_argument("--home", default=os.path.expanduser("~"), help=tr("init.help_home"))
    ap.add_argument("--base", help=tr("init.help_base"))
    ap.add_argument("--config", help=tr("init.help_config"))
    ap.add_argument("--json", action="store_true", help=tr("init.help_json"))
    a = ap.parse_args(argv)
    if a.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(a.config)
    import guided
    if (a.apply or a.yes) and guided.is_agent():
        print(agent_flag_help(os.path.abspath(a.ws), a.config), file=sys.stderr)
        return 2
    if a.apply and not a.yes:
        print(consent_help(), file=sys.stderr)
        return 2
    options = {"base": a.base} if a.base else None
    try:
        if a.apply and a.yes:     # non-interactive script path: the flags are the consent; agent environments were already refused above
            plan = run(a.ws, dry_run=False, consent=True, home=a.home, options=options, only=a.only)
            print(json.dumps(plan, ensure_ascii=False) if a.json else render(plan))
            return 1 if plan.get("failed") else 0
        if sys.stdin.isatty() and sys.stdout.isatty() and not a.json:
            res = interact_all(a.ws, sys.stdin, sys.stdout, home=a.home, only=a.only, options=options, config=a.config)
            return res["code"]
        plan = run(a.ws, dry_run=True, home=a.home, options=options, only=a.only)
        rows = _pending_rows(plan["ws"], a.home, a.only)
        code = EXIT_PENDING if any(r["state"] == "missing" for r in plan["items"]) else 0
    except InitError as e:
        print(f"init: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(dict(plan, pending=rows, exit_code=code, answer_with=interactive_command(plan["ws"], a.config)), ensure_ascii=False))
    else:
        text = render(plan)
        if rows:
            text += "\n\n" + guided.render_pending(plan["ws"], rows, interactive_command(plan["ws"], a.config))
        print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
