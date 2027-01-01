#!/usr/bin/env python3
import argparse
from contextvars import ContextVar
import dataclasses
import datetime
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from typing import Callable, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
if __name__ == "__main__":
    sys.modules.setdefault("init", sys.modules[__name__])


from init_contract import (SCHEMA, STATES, compare_versions, load_marker, marker_path, skill_version,  # noqa: E402,F401
                           _entry_problem, _vkey)
from init_i18n import tr  # noqa: E402
import ws_tools  # noqa: E402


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
    fingerprint: str = ""
    paths: tuple = ()
    installed_fingerprint: str = ""
    plain: str = ""


def content_fingerprint(hashes):
    data = json.dumps(hashes, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(data.encode()).hexdigest()


@dataclasses.dataclass
class Item:
    name: str
    version: int
    check: Callable
    question: str
    apply: Callable
    writes_repo: bool = False
    questions: tuple = ()
    explicit_consent: bool = False
    interactive_only: bool = False
    manual_only: bool = False
    refusal: Optional[tuple] = None


REGISTRY = []
NAME_RX = re.compile(r"^[a-z][a-z0-9_-]*$")


@dataclasses.dataclass
class Context:
    ws: str
    home: str
    consent: Optional[bool] = None
    options: dict = dataclasses.field(default_factory=dict)
    _locked_version: Optional[int] = dataclasses.field(default=None, init=False)


EXIT_PENDING = 3


def exit_code(plan, pending=("missing", "conflict")):
    if plan.get("failed"):
        return 1
    return EXIT_PENDING if any(r["state"] in pending for r in plan["items"]) else 0


def consent_help():
    return tr("init.consent_help")


def agent_flag_help(ws, config=None):
    return tr("init.agent_flag_help", command=interactive_command(ws, config))


def require_consent(consent):
    if consent is not True:
        raise ConsentRequired(consent_help())


def _atomic_write(path, text, executable=False):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".init-")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    if executable:
        os.chmod(tmp, 0o700)
    os.replace(tmp, path)


def _write_text(self, path, text, overwrite=False, executable=False):
    require_consent(self.consent)
    root = os.path.realpath(self.ws)
    real = os.path.realpath(path)
    if real != root and not real.startswith(root.rstrip(os.sep) + os.sep):
        raise InitError(tr("init.not_under_ws", path=path, ws=self.ws))
    ensure_outside_git(path)
    if os.path.exists(path) and not overwrite:
        raise InitError(tr("init.exists_no_overwrite", path=path))
    if self._locked_version is not None and os.path.isfile(path):
        with open(path, "rb") as current:
            if current.read() != text.encode("utf-8"):
                raise InitError(tr("init.version_required", version=self._locked_version))
    token = _active_item.set(None)
    try:
        _atomic_write(path, text, executable)
    finally:
        _active_item.reset(token)
    return path


Context.write_text = _write_text

_active_item = ContextVar("init_item", default=None)


def _protected_global(path, home):
    return path in [os.path.join(home, folder) for folder in (".claude", ".codex", ".gemini")] \
        or _protected_item(path, home)


def _protected_item(path, home):
    for folder in (".claude", ".codex", ".gemini", ".agents"):
        literal = os.path.join(home, folder)
        for base in (literal, os.path.realpath(literal)):
            if path.startswith(base + os.sep):
                rel = os.path.relpath(path, base).split(os.sep)
                if rel == ["settings.json"] or any(p in ("skills", "hooks", "hooks.json") for p in rel):
                    return True
        for name in ("settings.json", "hooks.json", "hooks", "skills"):
            target = os.path.realpath(os.path.join(home, folder, name))
            if path == target or path.startswith(target + os.sep):
                return True
    return False


def _crosses_global_link(path, root, home):
    pending = [path]
    seen = set()
    while pending:
        current = pending.pop()
        while current not in seen:
            seen.add(current)
            parent, name = os.path.split(current)
            if os.path.islink(current):
                directory = os.path.realpath(parent)
                link = os.path.join(directory, name)
                if not link.startswith(root + os.sep) and _protected_item(link, home):
                    return True
                pending.append(os.path.join(directory, os.readlink(current)))
            current = parent
    return False


def _guard_write(event, args):
    active = _active_item.get()
    if active is None:
        return
    ctx, callback = active
    if event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
        paths = args[:1]
    elif event in ("os.rename", "os.link"):
        paths = args[:2]
    elif event == "os.symlink":
        paths = args[1:2]
    elif event in ("os.remove", "os.rmdir", "os.truncate", "os.chmod"):
        paths = args[:1]
    else:
        return
    for path in paths:
        if isinstance(path, int):
            continue
        path = os.fsdecode(path)
        if not os.path.isabs(path):
            if event in ("os.remove", "os.rmdir") and callback is getattr(sys.modules.get("init_sandbox_image"), "apply", None):
                continue
            raise InitError(tr("init.direct_write", path=path))
        root = os.path.realpath(ctx.ws)
        home = os.path.realpath(ctx.home)
        if event in ("open", "os.truncate", "os.chmod"):
            followed = path
            real = os.path.realpath(path)
        else:
            followed, name = os.path.split(path.rstrip(os.sep) or os.sep)
            real = os.path.join(os.path.realpath(followed), name)
        if _crosses_global_link(followed, root, home):
            raise InitError(tr("init.direct_write", path=path))
        if real.startswith(root + os.sep):
            if event in ("os.symlink", "os.remove") and callback is getattr(sys.modules.get("init_harness"), "apply", None):
                continue
            if callback is getattr(sys.modules.get("init_sandbox_image"), "apply", None):
                parts = os.path.relpath(real, root).split(os.sep)
                if len(parts) >= 2 and parts[0] == ".box" and (parts[1] == "sandbox-image" or parts[1].startswith("dl-")):
                    continue
            raise InitError(tr("init.direct_write", path=path))
        if _protected_global(real, home):
            raise InitError(tr("init.direct_write", path=path))


sys.addaudithook(_guard_write)


def apply_item(item, ctx):
    require_consent(ctx.consent)
    token = _active_item.set((ctx, item.apply))
    try:
        return item.apply(ctx)
    finally:
        _active_item.reset(token)


def register(item, registry=None):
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
    REGISTRY.clear()
    _builtin_loaded.clear()


def items(registry=None):
    if registry is None:
        _ensure_builtin()
    return list(REGISTRY if registry is None else registry)


def _git_dir_of(path):
    probe = os.path.realpath(path)
    while not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["LC_ALL"] = "C"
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
    gd = _git_dir_of(path)
    if gd is not None:
        raise UnsafeLocation(tr("init.inside_git", path=path, git_dir=gd))


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _install_baseline(entry):
    if not entry:
        return None
    if entry["state"] != "done":
        return entry.get("baseline")
    return {k: entry[k] for k in ("version", "fingerprint") if k in entry}


def _next_marker(prev, rows, now):
    items = dict(prev["items"])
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
        baseline = _install_baseline(old)
        if baseline and r["state"] != "done":
            items[r["name"]]["baseline"] = baseline
    return {"schema": SCHEMA, "skill_version": skill_version(), "items": items}


def _marker_changed(prev, nxt):
    return prev["status"] != "ok" or bool(prev["problems"]) or prev["skill_version"] != nxt["skill_version"] \
        or prev["items"] != nxt["items"]


def write_marker(ctx, marker, now=None):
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
    try:
        token = _active_item.set((ctx, item.check))
        try:
            st = item.check(ctx)
        finally:
            _active_item.reset(token)
        if not isinstance(st, Status) or st.state not in STATES:
            raise ValueError(tr("init.unknown_state", state=getattr(st, 'state', st)))
    except Exception as e:  # noqa: BLE001
        return Status("conflict", tr("init.check_failed", error=e))
    return st


ACTION = {"done": "skip", "missing": "write", "conflict": "manual"}


def _action(item, st):
    if st.state == "missing" and item.manual_only:
        return "manual"
    return "ask" if st.state == "missing" and item.questions else ACTION[st.state]


def _row(item, st):
    return {"name": item.name, "version": item.version, "state": st.state, "detail": st.detail, "diff": st.diff,
            "question": item.question, "action": _action(item, st), "fingerprint": st.fingerprint,
            "paths": list(st.paths), "installed_fingerprint": st.installed_fingerprint, "plain": st.plain}


def _check_version(item, row, prev):
    baseline = _install_baseline(prev["items"].get(item.name))
    if item.name == "ws-harness" or item.manual_only or not baseline or item.version > baseline["version"]:
        return
    fingerprint = baseline.get("fingerprint") or row["installed_fingerprint"]
    if not fingerprint:
        return
    comparable = row["state"] == "done" or bool(row["fingerprint"])
    if item.version < baseline["version"] or (comparable and row["fingerprint"] != fingerprint):
        row.update(version_error=True, action="failed", state="conflict",
                   detail=tr("init.version_required", version=baseline["version"]))


def run(ws, dry_run=True, consent=None, registry=None, home=None, options=None, only=None, now=None, apply_only=None):
    ws = os.path.abspath(ws)
    if not os.path.isdir(ws):
        raise InitError(tr("init.ws_missing", ws=ws))
    if not dry_run:
        require_consent(consent)
    ensure_outside_git(ws)
    chosen = items(registry)
    if only is not None:
        unknown = [n for n in only if n not in {i.name for i in chosen}]
        if unknown:
            raise InitError(tr("init.items_not_found", names=", ".join(unknown)))
        chosen = [i for i in chosen if i.name in only]
    ctx = Context(ws, home or os.path.expanduser("~"), consent, dict(options or {}))
    ctx.options["plan_harness"] = any(i.name == "ws-harness" for i in chosen) and (
        apply_only is None or "ws-harness" in apply_only)
    rows = [_row(i, evaluate(i, ctx)) for i in chosen]
    ctx.options["plan_harness"] = False
    now = now or _now()
    prev = load_marker(ws)
    plan = {"applied": False, "ws": ws, "items": rows, "skill_version": skill_version(),
            "marker": {"path": prev["path"], "status": prev["status"], "reason": prev["reason"],
                       "problems": prev["problems"], "changed": False, "written": False}}
    for item, row in zip(chosen, rows):
        _check_version(item, row, prev)
    if any(i.name in ("ws-harness", "issue-pr-templates") for i in chosen):
        import init_items
        plan["warnings"] = init_items.target_warnings(ws)
    if dry_run:
        plan["marker"]["changed"] = _marker_changed(prev, _next_marker(prev, rows, now))
        return plan
    require_consent(consent)
    plan["applied"], plan["failed"] = True, any(r.get("version_error") for r in rows)
    for item, row in sorted(zip(chosen, rows), key=lambda pair: pair[0].name == "trust"):
        if ctx.options.get("grant") and row["state"] != "done" and (
                row["state"] == "conflict" or item.name not in apply_only):
            raise InitError(tr("upgrade.trust_failed" if item.name == "trust" else "upgrade.install_failed",
                               error=row["detail"]))
        if row["state"] != "missing" or item.questions or item.manual_only:
            continue
        if item.interactive_only and apply_only is None:
            row["action"], row["detail"] = "refused", tr("init.interactive_only_refused", detail=row["detail"])
            continue
        if apply_only is not None and item.name not in apply_only:
            row["action"] = "declined"
            continue
        baseline = _install_baseline(prev["items"].get(item.name))
        if (item.name != "ws-harness" and baseline and baseline.get("fingerprint")
                and not row["fingerprint"] and item.version == baseline["version"]):
            ctx._locked_version = item.version
        try:
            apply_item(item, ctx)
            row["action"] = "applied"
        except ConsentRequired:
            raise
        except Exception as e:  # noqa: BLE001
            row["action"], row["detail"], plan["failed"] = "failed", tr("init.write_failed", error=e), True
        finally:
            ctx._locked_version = None
        st = evaluate(item, ctx)
        row["state"], row["diff"], row["fingerprint"], row["paths"] = st.state, st.diff, st.fingerprint, list(st.paths)
        if row["action"] == "applied":
            row["detail"] = st.detail
        if row["action"] == "applied" or st.state == "done":
            _check_version(item, row, prev)
            if row.get("version_error"):
                plan["failed"] = True
        if ctx.options.get("grant") and (plan["failed"] or st.state != "done"):
            raise InitError(tr("upgrade.trust_failed" if item.name == "trust" else "upgrade.install_failed",
                               error=row["detail"]))
    if any(r["name"] == "trust" and r["action"] == "applied" for r in rows):
        for item, row in zip(chosen, rows):
            if item.name == "ws-harness" and row["state"] == "done":
                row["detail"] = evaluate(item, ctx).detail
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


def one_line(text):
    return "; ".join(ln.strip() for ln in str(text).splitlines() if ln.strip())


def render(plan, footer=True):
    lines = [tr("init.workspace", ws=plan['ws'], version=plan['skill_version'])]
    lines.extend(plan.get("warnings", []))
    for r in plan["items"]:
        lines.append(f"{ICON[r['state']]} {r['name']} v{r['version']}  {tr(LABEL_KEY[r['state']])}  → {tr(ACTION_KEY[r['action']])}")
        if text := one_line(r["plain"] or r["detail"]):
            lines.append(f"    {text}")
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
    enter_ok = _is_tty(inp) and not item.explicit_consent
    hint = "[Y/n/s]" if enter_ok else "[y/n/s]"
    enter = tr("init.enter_means_y") if enter_ok else tr("init.enter_typed")
    while True:
        out.write(f"[{item.name}] {item.question} {hint} > ")
        out.flush()
        line = inp.readline()
        if line == "":
            return "s"
        if enter_ok and line.strip() == "":
            return "y"
        c = CHOICES.get(line.strip().lower())
        if c:
            return c
        retry = tr("init.choose_retry", enter=tr("init.retry_enter_y") if enter_ok else tr("init.retry_enter_typed"))
        out.write(f"  {retry}; {tr('init.choose_help', enter=enter)}\n")


def _final_trust(plan, home, approved, answers, accepted=None):
    import target
    item = next((i for i in approved if i.name == "trust"), None)
    if item is None:
        return
    options = {"plan_harness": any(i.name == "ws-harness" for i in approved), "accepted": accepted}
    for q, value in answers:
        if q.key == target.KEY:
            options["preview_target"] = value
    row = next(r for r in plan["items"] if r["name"] == "trust")
    status = evaluate(item, Context(plan["ws"], home, None, options))
    if status.state == "conflict":
        raise InitError(status.detail)
    row.update(_row(item, status))


def _preview(out, plan, items, answers, ws):
    import guided
    out.write("\n" + tr("init.will_write") + "\n")
    by = {r["name"]: r for r in plan["items"]}
    for it in items:
        r = by[it.name]
        out.write(f"  [{it.name}] {one_line(r['detail'])}\n")
    for q, v in answers:
        out.write(guided.answer_line(ws, q, v, "←"))
    out.write(f"  {marker_path(ws)}  <-  {tr('init.preview_marker')}\n")


def interact(ws, inp, out, home=None, registry=None, only=None, env=None, options=None, now=None, config=None):
    import guided
    guided.require_interactive(inp, out, env, registry, only, interactive_command(ws, config))
    ws = os.path.abspath(ws)
    home = home or os.path.expanduser("~")
    plan = run(ws, dry_run=True, registry=registry, home=home, options=options, only=only, now=now)
    out.write(render(plan, footer=False) + "\n")
    by_name = {i.name: i for i in items(registry)}
    approved, answers, skipped = [], [], []
    hinted = False
    for row in plan["items"]:
        if row["state"] != "missing":
            continue
        item = by_name[row["name"]]
        if item.manual_only:
            continue
        if item.questions:
            if not hinted:
                out.write("\n" + guided.skip_once())
                hinted = True
            out.write(f"\n[{item.name}] {item.question}\n")
            for q in item.questions:
                if guided._load(ws, q)[0] != "absent":
                    continue
                v = guided._ask_one(q, inp, out, None if item.explicit_consent else guided.default_for(q, ws), ws, env)
                if v is guided.SKIPPED:
                    skipped.append(item.name)
                else:
                    answers.append((q, v))
        elif (choice := _choose(item, inp, out)) == "y":
            approved.append(item)
        elif choice == "n" and item.refusal:
            answers.append(item.refusal)
        else:
            skipped.append(item.name)
    pending = bool(skipped)
    marker_only = not approved and not answers and not pending and plan["marker"]["changed"]
    res = {"plan": plan, "approved": [i.name for i in approved], "answered": [q.id for q, _ in answers],
           "skipped": sorted(set(skipped)), "written": False}
    if approved or answers or marker_only:
        _final_trust(plan, home, approved, answers)
        _preview(out, plan, approved, answers, ws)
        out.write(tr("init.confirm"))
        out.flush()
        raw = inp.readline()
        answer = raw.strip().lower()
        out.write("\n")
        if raw != "" and answer in ("", "y", "yes"):
            options = dict(options or {}, interactive=True, approved_plan=plan)
            ctx = Context(ws, home, True, options)
            if answers:
                guided.write_answers(ctx, answers)
            res["plan"] = run(ws, dry_run=False, consent=True, registry=registry, home=home, options=options, only=only,
                              now=now, apply_only={i.name for i in approved})
            res["written"] = True
            out.write(render(res["plan"]) + "\n")
    res["code"] = exit_code(res["plan"])
    return res


def _plan_once(out, plan, ws, bulk, values, risky, excluded, done):
    by = {r["name"]: r for r in plan["items"]}
    out.write(tr("init.workspace", ws=plan["ws"], version=plan["skill_version"]) + "\n")
    for warning in plan.get("warnings", []):
        out.write(warning + "\n")
    m = plan["marker"]
    if m["status"] == "corrupt":
        out.write(tr("init.marker_corrupt", path=m["path"], reason=m["reason"]) + "\n")
    for pr in m["problems"]:
        out.write(tr("init.marker_bad_item", problem=pr) + "\n")
    writes = bool(bulk or values or risky or m["changed"])
    if writes:
        out.write("\n" + tr("init.once_plan") + "\n")
    for it in bulk + risky + values:
        tag = ""
        if it in risky:
            tag = tr("init.once_risky")
        elif it in bulk and it.explicit_consent:
            tag = tr("init.once_risky_combined")
        row = by[it.name]
        out.write(f"  {row['plain']}\n" if row["plain"] else f"  [{it.name}] {row['detail']}{tag}\n")
    if writes:
        out.write(f"  {marker_path(ws)}  <-  {tr('init.preview_marker')}\n")
    if excluded:
        out.write("\n" + tr("init.once_excluded") + "\n")
        for r in excluded:
            label = tr(LABEL_KEY["conflict"]) if r["state"] == "conflict" else tr("init.action_manual")
            out.write(f"  [{r['name']}] {label}: {r['detail']}\n")
    if done:
        out.write(tr("init.once_done", n=done) + "\n")


def _ask_model(config, inp, out):
    path = config or os.environ.get("HERDR_TRACKS_CONFIG")
    if path:
        try:
            with open(path, "rb") as f:
                agents = tomllib.load(f).get("agents", {})
        except (OSError, ValueError):
            return
        if isinstance(agents, dict) and any(isinstance(a, dict) and (a.get("model") or a.get("effort"))
                                            for a in agents.values()):
            return
    out.write(tr("init.model_choice"))
    out.flush()
    answer = inp.readline().strip().lower()
    out.write("\n")
    if answer not in ("", "y", "yes"):
        raise InitError(tr("init.model_config"))


def interact_all(ws, inp, out, home=None, registry=None, only=None, env=None, options=None, now=None, config=None,
                 grant_prompt=None):
    import guided
    guided.require_interactive(inp, out, env, registry, only, interactive_command(ws, config))
    ws = os.path.abspath(ws)
    home = home or os.path.expanduser("~")
    plan = run(ws, dry_run=True, registry=registry, home=home, options=options, only=only, now=now)
    by_name = {i.name: i for i in items(registry)}
    bulk, values, risky, excluded, done = [], [], [], [], 0
    for row in plan["items"]:
        item = by_name[row["name"]]
        if only and item.name in only and item.name in ("role-switch", "role-chain") and row["state"] == "done":
            values.append(item)
        elif row["state"] == "done":
            done += 1
        elif row["state"] == "conflict" or item.manual_only:
            excluded.append(row)
        elif item.questions:
            values.append(item)
        elif item.explicit_consent and not grant_prompt:
            risky.append(item)
        else:
            bulk.append(item)
    if grant_prompt and values and not excluded and by_name["trust"] not in bulk:
        bulk.append(by_name["trust"])
    deferred = [i for i in bulk if i.name == "trust" and values]
    _plan_once(out, plan, ws, [i for i in bulk if i not in deferred], values, risky, excluded, done)
    if grant_prompt and excluded:
        row = excluded[0]
        raise InitError(tr("upgrade.preview_failed" if row["name"] == "trust" else "upgrade.install_failed",
                           error=row["detail"]))
    if registry is None and only is None and grant_prompt is None:
        _ask_model(config, inp, out)
    approved, answers, skipped = list(bulk), [], []
    drafted = None
    if risky or any(not guided.draft_for(q, ws, env) for item in values for q in item.questions):
        out.write("\n" + tr("init.once_answers", hint=guided.skip_once()) + "\n")
    for item in values:
        for q in item.questions:
            state, old = guided._load(ws, q)
            editing = only and item.name in only and item.name in ("role-switch", "role-chain")
            if state != "absent" and not editing:
                continue
            if draft := guided.draft_for(q, ws, env):
                out.write("\n")
                guided.show_draft(q, draft, ws, out)
                answers.append((q, draft))
                drafted = item, q
                continue
            default = old if editing and state == "ok" else guided.default_for(q, ws)
            v = guided._ask_one(q, inp, out, None if item.explicit_consent else default, ws, env)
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
    if grant_prompt and skipped:
        raise InitError(tr("upgrade.install_failed", error=", ".join(skipped)))
    if approved or answers or marker_only or grant_prompt:
        if deferred:
            _final_trust(plan, home, approved, answers, (options or {}).get("accepted"))
            _preview(out, plan, deferred, answers, ws)
        elif answers:
            out.write("\n" + tr("init.will_write") + "\n")
            for q, v in answers:
                out.write(guided.answer_line(ws, q, v, "←"))
        if grant_prompt:
            for row in plan["items"]:
                if row["state"] == "missing":
                    for path in row["paths"]:
                        out.write(f"  {path}\n")
        prompt, answer = grant_prompt or tr("init.once_confirm"), None
        if drafted:
            item, q = drafted
            answer = guided.confirm_draft(q, ws, inp, out, prompt, "yes" if grant_prompt else "y", answers)
            if answer == guided.SKIP and not grant_prompt:
                answers = [(a, v) for a, v in answers if a is not q]
                res["answered"].remove(q.id)
                res["skipped"] = sorted({*skipped, item.name})
                answer = None if approved or answers else ""
        if answer is None:
            out.write("\n" + prompt)
            out.flush()
            answer = inp.readline().strip().lower()
            out.write("\n")
        if grant_prompt and answer != "yes":
            raise InitError(tr("upgrade.cancel"))
        if answer == "e":
            out.write(tr("init.once_item_by_item") + "\n")
            return interact(ws, inp, out, home=home, registry=registry, only=only, env=env, options=options, now=now,
                            config=config)
        if answer in ("y", "yes"):
            options = dict(options or {}, interactive=True, approved_plan=plan)
            if grant_prompt:
                options["grant"] = True
            ctx = Context(ws, home, True, options)
            if answers:
                guided.write_answers(ctx, answers, edit_roles=bool(only))
            res["plan"] = run(ws, dry_run=False, consent=True, registry=registry, home=home, options=options, only=only,
                              now=now, apply_only={i.name for i in approved})
            res["written"] = True
            out.write(render(res["plan"]) + "\n")
        else:
            out.write(tr("init.once_nothing") + "\n")
    res["code"] = exit_code(res["plan"])
    return res


def config_arg(config):
    return f" --config {shlex.quote(os.path.abspath(config))}" if config else ""


def interactive_command(ws, config=None):
    return f"python3 -I {shlex.quote(os.path.join(HERE, 'init.py'))} --ws {ws}{config_arg(config)}"


def _pending_rows(ws, home, only):
    import guided
    its = [i for i in items() if only is None or i.name in only]
    return guided.pending_list(ws, home, its)


def preset_config(argv):
    pre = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    pre.add_argument("--config")
    known, _ = pre.parse_known_args(argv)
    if known.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(known.config)


def print_hook_reminder(plan, home):
    import ws_harness
    ws = plan["ws"]
    if (os.path.isfile(os.path.join(ws, ws_harness.CODEX_HOOKS))
            and not ws_harness.codex_hook_trusted(home, ws)):
        try:
            state = ws_harness.codex_hook_state(home)
            for key, digest in ws_harness.codex_hook_hashes(ws):
                if state.get(key, {}).get("trusted_hash") != digest:
                    print(f"  [codex] {key}")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            print(tr("items.trust_conflict", error=e))
        print(tr("harness.codex_dispatch", command=ws_harness.codex_trust_command(ws)))


def main(argv=None):
    preset_config(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description=tr("init.description"),
        allow_abbrev=False)
    ap.add_argument("--ws", required=True, help=tr("init.help_ws"))
    ap.add_argument("--apply", action="store_true", help=tr("init.help_apply"))
    ap.add_argument("--yes", action="store_true", help=tr("init.help_yes"))
    ap.add_argument("--only", action="append", help=tr("init.help_only"))
    ap.add_argument("--home", default=os.path.expanduser("~"), help=tr("init.help_home"))
    ap.add_argument("--base", help=tr("init.help_base"))
    ap.add_argument("--config", help=tr("init.help_config"))
    ap.add_argument("--json", action="store_true", help=tr("init.help_json"))
    upgrade = ap.add_mutually_exclusive_group()
    upgrade.add_argument("--grant-upgrade", action="store_true")
    upgrade.add_argument("--revoke-upgrade", action="store_true")
    upgrade.add_argument("--delegated-upgrade", action="store_true")
    upgrade.add_argument("--restore-upgrade", metavar="BACKUP")
    upgrade.add_argument("--register-tool", metavar="PATH", help=tr("tools.help_register"))
    upgrade.add_argument("--list-tools", action="store_true", help=tr("tools.help_list"))
    upgrade.add_argument("--remove-tool", metavar="PATH", help=tr("tools.help_remove"))
    ap.add_argument("--interpreter", choices=ws_tools.INTERPRETERS, help=tr("tools.help_interpreter"))
    ap.add_argument("--role", action="append", choices=ws_tools.ROLES, help=tr("tools.help_role"))
    a = ap.parse_args(argv)
    if a.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(a.config)
    import guided
    if (a.apply or a.yes) and guided.is_agent():
        print(agent_flag_help(os.path.abspath(a.ws), a.config), file=sys.stderr)
        return 2
    if a.apply and not a.yes and not a.grant_upgrade:
        print(consent_help(), file=sys.stderr)
        return 2
    options = {"base": a.base} if a.base else None
    try:
        if a.grant_upgrade or a.revoke_upgrade or a.delegated_upgrade or a.restore_upgrade is not None:
            import delegated_upgrade
            return delegated_upgrade.run(a)
        if (a.list_tools or a.register_tool is not None or a.remove_tool is not None
                or a.interpreter or a.role):
            import init_tools
            return init_tools.run(a)
        if a.apply and a.yes:
            plan = run(a.ws, dry_run=False, consent=True, home=a.home, options=options, only=a.only)
            print(json.dumps(plan, ensure_ascii=False) if a.json else render(plan))
            if not a.json:
                print_hook_reminder(plan, a.home)
            return exit_code(plan)
        if sys.stdin.isatty() and sys.stdout.isatty() and not a.json:
            res = interact_all(a.ws, sys.stdin, sys.stdout, home=a.home, only=a.only, options=options, config=a.config)
            print_hook_reminder(res["plan"], a.home)
            return res["code"]
        plan = run(a.ws, dry_run=True, home=a.home, options=options, only=a.only)
        rows = _pending_rows(plan["ws"], a.home, a.only)
        code = exit_code(plan)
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
        print_hook_reminder(plan, a.home)
    return code


if __name__ == "__main__":
    sys.exit(main())
