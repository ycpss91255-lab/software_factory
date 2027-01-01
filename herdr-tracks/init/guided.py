#!/usr/bin/env python3
import argparse
import dataclasses
import json
import os
import re
import shlex
import sys
from typing import Callable, Optional, Union

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
if __name__ == "__main__":
    sys.modules.setdefault("guided", sys.modules[__name__])
import init  # noqa: E402
import herdr_space  # noqa: E402
from init_i18n import tr  # noqa: E402

ID_RX = re.compile(r"^[a-z][a-z0-9_-]*$")
KEY_RX = re.compile(r"^[a-z][a-z0-9_-]*$")

AGENT_ENV = "HERDR_TRACKS_AGENT"
EXIT_PENDING = 3
EXIT_REFUSED = 2


class NotInteractive(init.InitError):
    pass


class AgentRefused(init.InitError):
    pass


@dataclasses.dataclass
class Question:
    id: str
    key: str
    prompt: str
    help: str
    validate: Callable
    default: Optional[Union[str, Callable]] = None
    explicit_consent: bool = False
    choices: tuple = ()
    ws_validate: Optional[Callable] = None
    ws_prompt: Optional[Callable] = None
    create_space: Optional[str] = None
    explain: Optional[Callable] = None
    show: Optional[Callable] = None
    more: Optional[Callable] = None
    draft_env: Optional[str] = None


def prompt_for(q, ws=None):
    if q.ws_prompt and ws:
        try:
            text = q.ws_prompt(ws)
        except Exception:  # noqa: BLE001
            text = None
        if _text(text):
            return text
    return q.prompt


def _check(q, value, ws):
    v = q.validate(value)
    return q.ws_validate(ws, v) if q.ws_validate and ws else v


def _text(v):
    return isinstance(v, str) and bool(v.strip())


def validate_questions(questions, existing=()):
    seen_id = {q.id for q in existing}
    seen_key = {q.key for q in existing}
    for q in questions:
        if not isinstance(q.id, str) or not ID_RX.match(q.id):
            raise init.InitError(tr("guided.bad_id", id=q.id))
        if not isinstance(q.key, str) or not KEY_RX.match(q.key):
            raise init.InitError(tr("guided.bad_key", id=q.id, key=q.key))
        if not _text(q.prompt) or not _text(q.help):
            raise init.InitError(tr("guided.bad_text", id=q.id))
        if not callable(q.validate):
            raise init.InitError(tr("guided.bad_validate", id=q.id))
        if q.id in seen_id or q.key in seen_key:
            raise init.InitError(tr("guided.duplicate", id=q.id, key=q.key))
        seen_id.add(q.id)
        seen_key.add(q.key)
        if q.explicit_consent and q.default is not None:
            raise init.InitError(tr("guided.consent_default", id=q.id))
        if q.default is not None and not callable(q.default):
            try:
                q.validate(q.default)
            except ValueError as e:
                raise init.InitError(tr("guided.bad_default", id=q.id, error=e)) from e
            if not _text(q.default):
                raise init.InitError(tr("guided.empty_default", id=q.id))


SETTINGS_DIR = "settings"


def default_for(q, ws):
    if q.explicit_consent:
        return None
    d = q.default
    if callable(d):
        try:
            d = d(ws)
        except Exception:  # noqa: BLE001
            return None
    if not isinstance(d, str) or not _text(d):
        return None
    try:
        q.validate(d)
    except ValueError:
        return None
    return d


def settings_path(ws, key):
    if not isinstance(key, str) or not KEY_RX.match(key):
        raise init.InitError(tr("guided.invalid_key", key=key))
    return os.path.join(ws, ".herdr-tracks", SETTINGS_DIR, key + ".json")


def _load(ws, q):
    path = settings_path(ws, q.key)
    if not os.path.exists(path):
        return "absent", None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        expected = dict if q.key == "role_switch" else str
        if not isinstance(d, dict) or d.get("key") != q.key or not isinstance(d.get("value"), expected):
            raise ValueError(tr("guided.not_key_value"))
        return "ok", _check(q, d["value"], ws)
    except (OSError, ValueError) as e:
        return "bad", tr("guided.unusable", path=path, error=e)


def status(ctx, questions):
    missing, bad = [], []
    for q in questions:
        st, info = _load(ctx.ws, q)
        if st == "absent":
            missing.append(q.key)
        elif st == "bad":
            bad.append(info)
    if bad:
        return init.Status("conflict", "; ".join(bad))
    if missing:
        return init.Status("missing", tr("guided.missing_settings", keys=", ".join(missing)))
    return init.Status("done", tr("guided.settings_complete", keys=", ".join(q.key for q in questions)))


def write_answers(ctx, pairs, *, edit_roles=False):
    import role_chain
    editable = {*role_chain.SETTING_KEYS.values(), "role_switch"} if edit_roles else set()
    init.require_consent(ctx.consent)
    todo = []
    for q, raw in pairs:
        value = _check(q, raw, ctx.ws)
        if q.key == herdr_space.CODE_KEY:
            herdr_space.check_available(ctx.ws, value)
        path = settings_path(ctx.ws, q.key)
        if os.path.exists(path) and q.key not in editable:
            raise init.InitError(tr("init.exists_no_overwrite", path=path))
        todo.append((q, path, value))
    for q, path, value in todo:
        init.ensure_outside_git(path)
    for q, path, value in todo:
        if q.key == herdr_space.KEY:
            try:
                rows = herdr_space.spaces()
                if not herdr_space.resolve(value, rows) and q.create_space == value:
                    herdr_space.run("create", "--label", value, "--cwd", ctx.ws, "--no-focus")
                    rows = herdr_space.spaces()
                if not herdr_space.resolve(value, rows):
                    raise ValueError(tr("items.space_help"))
            except ValueError as exc:
                raise init.InitError(str(exc)) from exc
        ctx.write_text(path, json.dumps({"key": q.key, "value": value}, ensure_ascii=False, indent=2) + "\n",
                       overwrite=q.key in editable)
    return [p for _, p, _ in todo]


def question_item(name, version, questions, question):
    qs = tuple(questions)
    return init.Item(name, version, lambda ctx: status(ctx, qs), question, _no_apply, questions=qs)


def _no_apply(ctx):
    raise init.InitError(tr("guided.no_apply"))


def _pending(ws, home, items):
    ctx = init.Context(ws, home or os.path.expanduser("~"))
    out = []
    for it in items:
        if not it.questions or init.evaluate(it, ctx).state != "missing":
            continue
        out += [(it, q) for q in it.questions if _load(ws, q)[0] == "absent"]
    return out


SKIP = "/skip"
MORE = "?"
SKIPPED = object()


def _ask_line(q, default, ws=None):
    parts = [prompt_for(q, ws)]
    if default is not None:
        parts.append(tr("guided.ask_default", default=default))
    if q.choices:
        parts.append(tr("guided.ask_choices", choices="/".join(q.choices)))
    if q.explicit_consent:
        parts.append(tr("guided.ask_typed"))
    if q.more:
        parts.append(tr("guided.ask_more", key=MORE))
    return "".join(parts) + " > "


def draft_for(q, ws, env=None):
    if not q.draft_env:
        return None
    text = (os.environ if env is None else env).get(q.draft_env, "").strip()
    if not text.isprintable() or text.startswith("{"):
        return None
    try:
        return _check(q, text, ws)
    except ValueError:
        return None


def show_draft(q, draft, ws, out):
    if q.explain:
        out.write(q.explain(ws) + "\n")
    out.write(tr("guided.draft", text=q.show(draft)) + "\n")


def confirm_draft(q, ws, inp, out, prompt, key, answers):
    while True:
        out.write("\n" + tr("guided.draft_hint", key=key, more=MORE, skip=SKIP) + "\n" + prompt)
        out.flush()
        reply = inp.readline().strip()
        out.write("\n")
        if reply == MORE:
            out.write(q.more(ws) + "\n")
            continue
        if reply.lower() == SKIP:
            return SKIP
        try:
            value = _check(q, reply, ws)
        except ValueError:
            return reply.lower()
        answers[:] = [(a, value if a is q else v) for a, v in answers]
        out.write(answer_line(ws, q, value, "←"))


def answer_line(ws, q, value, arrow):
    return f"  {q.show(value)}\n" if q.show else f"  {settings_path(ws, q.key)}  {arrow}  {value}\n"


def skip_once():
    return tr("guided.skip_once", skip=SKIP)


def _script_ancestor():
    if not sys.platform.startswith("linux"):
        return False
    pid = os.getppid()
    while pid > 1:
        try:
            with open(f"/proc/{pid}/stat", "rb") as stat:
                name, _, fields = stat.read().rpartition(b") ")
            if name.partition(b"(")[2] == b"script":
                return True
            pid = int(fields.split()[1])
        except (OSError, ValueError, IndexError):
            return True
    return False


def _ask_one(q, inp, out, default=None, ws=None, env=None):
    if q.key == herdr_space.KEY:
        q.create_space = None
        try:
            rows = herdr_space.spaces()
        except ValueError as exc:
            out.write(str(exc) + "\n")
            return SKIPPED
        out.write(tr("items.space_list", names=", ".join(str(r["label"]) for r in rows if r.get("label"))) + "\n")
    if q.explicit_consent:
        default = None
    draft = draft_for(q, ws, env)
    if draft:
        show_draft(q, draft, ws, out)
    elif q.explain:
        out.write(q.explain(ws) + "\n")
    while True:
        if draft:
            out.write(tr("guided.draft_hint", key="y", more=MORE, skip=SKIP) + "\n")
        out.write(_ask_line(q, default, ws))
        out.flush()
        line = inp.readline()
        if line == "":
            return SKIPPED
        line = line.strip()
        if line == SKIP:
            return SKIPPED
        if line == MORE and q.more:
            out.write(q.more(ws) + "\n")
            continue
        if draft and line.lower() in ("y", "yes"):
            return draft
        if line == "" and default is not None:
            line = default
        try:
            value = _check(q, line, ws)
            if q.key == herdr_space.KEY and not herdr_space.resolve(value, rows):
                environ = os.environ if env is None else env
                if (any(environ.get(k) for k in ("CLAUDECODE", "CODEX_THREAD_ID", "CODEX_SESSION_ID"))
                        or _script_ancestor()):
                    out.write(tr("items.space_defer") + "\n")
                    return SKIPPED
                out.write(tr("items.space_create", name=value))
                out.flush()
                if inp.readline().strip().lower() not in ("y", "yes"):
                    return SKIPPED
                q.create_space = value
            return value
        except ValueError as e:
            out.write("  " + tr("guided.invalid", error=e, help=q.help) + "\n")


def is_agent(env=None):
    environ = os.environ if env is None else env
    return environ.get(AGENT_ENV, "").strip().lower() not in ("", "0", "false")


def require_interactive(inp, out, env, registry, only, command, *, guided_mode=False):
    agent = is_agent(env)
    if not agent and init._is_tty(inp):
        return
    selected = (it for it in init.items(registry) if only is None or it.name in only)
    if any(q.key == herdr_space.KEY for it in selected for q in it.questions):
        out.write(tr("items.space_defer") + "\n")
    if agent:
        key = "guided.agent" if guided_mode else "init.interact_agent"
        raise AgentRefused(tr(key, env=AGENT_ENV, command=command))
    key = "guided.not_tty" if guided_mode else "init.interact_not_tty"
    raise NotInteractive(tr(key, command=command))


def session(ws, inp, out, home=None, items=None, only=None, env=None, config=None):
    require_interactive(inp, out, env, items, only, answer_command(ws, config), guided_mode=True)
    ws = os.path.abspath(ws)
    home = home or os.path.expanduser("~")
    answers, skipped = [], []
    pending = _pending(ws, home, init.items() if items is None else items)
    if pending:
        out.write(skip_once() + "\n")
    for it, q in pending:
        value = _ask_one(q, inp, out, default_for(q, ws), ws, env)
        if value is SKIPPED:
            skipped.append(q.id)
        else:
            answers.append((q, value))
    res = {"answered": [q.id for q, _ in answers], "skipped": skipped, "written": []}
    if not answers:
        return res
    out.write("\n" + tr("init.will_write") + "\n")
    for q, v in answers:
        out.write(answer_line(ws, q, v, "<-"))
    out.write(tr("guided.confirm"))
    out.flush()
    ok = inp.readline().strip().lower() in ("y", "yes")
    if ok:
        res["written"] = write_answers(init.Context(ws, home, True), answers)
    return res



def pending_list(ws, home=None, items=None):
    ws = os.path.abspath(ws)
    its = init.items() if items is None else items
    return [{"item": it.name, "id": q.id, "key": q.key, "prompt": prompt_for(q, ws), "help": q.help, "default": default_for(q, ws),
             "path": settings_path(ws, q.key)} for it, q in _pending(ws, home, its)]


def answer_command(ws, config=None):
    return f"python3 -I {shlex.quote(os.path.join(HERE, 'guided.py'))} --ws {ws}{init.config_arg(config)}"


def render_pending(ws, rows, command=None):
    if not rows:
        return tr("guided.no_pending")
    lines = [tr("guided.pending_header", n=len(rows))]
    for r in rows:
        default = tr("guided.ask_default", default=r["default"]) if r["default"] is not None else ""
        lines.append(tr("guided.pending_row", item=r["item"], id=r["id"], prompt=r["prompt"], default=default,
                        path=r["path"]))
    if any(r.get("key") == herdr_space.KEY for r in rows):
        lines.append(tr("items.space_defer"))
    lines.append(tr("guided.pending_footer", command=command or answer_command(ws)))
    return "\n".join(lines)


def main(argv=None):
    init.preset_config(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description=tr("guided.description"))
    ap.add_argument("--ws", required=True, help=tr("guided.help_ws"))
    ap.add_argument("--home", default=os.path.expanduser("~"), help=tr("guided.help_home"))
    ap.add_argument("--only", action="append", help=tr("init.help_only"))
    ap.add_argument("--config", help=tr("init.help_config"))
    ap.add_argument("--json", action="store_true", help=tr("guided.help_json"))
    a = ap.parse_args(argv)
    if a.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(a.config)
    try:
        ws = os.path.abspath(a.ws)
        if not os.path.isdir(ws):
            raise init.InitError(tr("guided.ws_missing", ws=ws))
        init.ensure_outside_git(ws)
        items = init.items()
        if a.only:
            unknown = [n for n in a.only if n not in {i.name for i in items}]
            if unknown:
                raise init.InitError(tr("init.items_not_found", names=", ".join(unknown)))
            items = [i for i in items if i.name in a.only]
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            rows = pending_list(ws, a.home, items)
            code = EXIT_PENDING if rows else 0
            if a.json:
                print(json.dumps({"ws": ws, "pending": rows, "exit_code": code, "answer_with": answer_command(ws, a.config)},
                                 ensure_ascii=False))
            else:
                print(render_pending(ws, rows, answer_command(ws, a.config)))
            return code
        res = session(ws, sys.stdin, sys.stdout, home=a.home, items=items, config=a.config)
    except init.InitError as e:
        print(f"guided: {e}", file=sys.stderr)
        return EXIT_REFUSED
    print(tr("guided.summary", written=len(res['written']), skipped=len(res['skipped'])))
    return EXIT_PENDING if res["skipped"] or (res["answered"] and not res["written"]) else 0


if __name__ == "__main__":
    sys.exit(main())
