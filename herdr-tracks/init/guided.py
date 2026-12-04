#!/usr/bin/env python3
"""Guided setup (#252): a fixed script checks, asks the user when something is missing, and the agent never guesses a value.

Question registration: an item declares questions with init.Item(questions=(guided.Question(...), ...)) (prefer building the item with guided.question_item).
  Question.id        question id (lowercase alphanumerics, -, _; unique across the registry)
  Question.key       target settings key (the answer is stored as <ws>/.herdr-tracks/settings/<key>.json; unique across the registry)
  Question.prompt    question text; Question.help explanation (shown for every question)
  Question.validate  validation function: validate(raw string) -> normalized value; raises ValueError on a bad format (the message is shown and the question is asked again)
  Question.default   default value (optional; must pass validate). Used only when asked one by one in a TTY and the user accepts it with Enter; never applied without a TTY or on the agent path.
                     May be a string, or a function "default(ws) -> string or None" (#242: the default is computed by a read-only query); the function is called only when asking and when listing pending answers,
                     never at registration or import time; an exception, None, or a value that fails validate all count as no default
"""
import argparse
import dataclasses
import json
import os
import re
import sys
from typing import Callable, Optional, Union

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))  # shared code (#287)
if __name__ == "__main__":             # when run as a script, make `import guided` in init and init_items get this same module
    sys.modules.setdefault("guided", sys.modules[__name__])
import init  # noqa: E402

ID_RX = re.compile(r"^[a-z][a-z0-9_-]*$")
KEY_RX = re.compile(r"^[a-z][a-z0-9_-]*$")

AGENT_ENV = "HERDR_TRACKS_AGENT"
EXIT_PENDING = 3       # questions are still pending (without a TTY only the list is shown, or some were skipped after asking)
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
    explicit_consent: bool = False    # high-risk consent (#290): when true, Enter is not accepted and no default is applied, only typed input; must not carry a default at registration


def _text(v):
    return isinstance(v, str) and bool(v.strip())


def validate_questions(questions, existing=()):
    """Validate question declarations at registration; any violation (including an id or key duplicating existing) always raises InitError."""
    seen_id = {q.id for q in existing}
    seen_key = {q.key for q in existing}
    for q in questions:
        if not isinstance(q.id, str) or not ID_RX.match(q.id):
            raise init.InitError(f"Question id must be lowercase alphanumerics, - or _ and start with a letter: {q.id!r}")
        if not isinstance(q.key, str) or not KEY_RX.match(q.key):
            raise init.InitError(f"Settings key of question {q.id} must be lowercase alphanumerics, - or _ and start with a letter (no paths): {q.key!r}")
        if not _text(q.prompt) or not _text(q.help):
            raise init.InitError(f"Question {q.id} needs question text (prompt) and an explanation (help)")
        if not callable(q.validate):
            raise init.InitError(f"Question {q.id} needs a callable validation function (validate)")
        if q.id in seen_id or q.key in seen_key:
            raise init.InitError(f"Question {q.id} (key {q.key}) duplicates an already registered question id or settings key")
        seen_id.add(q.id)
        seen_key.add(q.key)
        if q.explicit_consent and q.default is not None:
            raise init.InitError(f"Question {q.id} is a high-risk consent (explicit_consent) and must not have a default")
        if q.default is not None and not callable(q.default):
            try:
                q.validate(q.default)
            except ValueError as e:
                raise init.InitError(f"Default of question {q.id} is invalid: {e}") from e
            if not _text(q.default):
                raise init.InitError(f"Default of question {q.id} must not be empty")


SETTINGS_DIR = "settings"


def default_for(q, ws):
    """The current default of a question (string or None): a function default is only called here; an exception, a non-string, or a value that fails validate is always treated as no default, never guessed."""
    if q.explicit_consent:      # high-risk consent never accepts a default (#290), even if one was slipped in at declaration
        return None
    d = q.default
    if callable(d):
        try:
            d = d(ws)
        except Exception:  # noqa: BLE001  the default is only a hint; a failed query must not block the questions
            return None
    if not isinstance(d, str) or not _text(d):
        return None
    try:
        q.validate(d)
    except ValueError:
        return None
    return d


def settings_path(ws, key):
    """The only location of an answer: <ws>/.herdr-tracks/settings/<key>.json (not in repo history)."""
    if not isinstance(key, str) or not KEY_RX.match(key):
        raise init.InitError(f"Invalid settings key: {key!r}")
    return os.path.join(ws, ".herdr-tracks", SETTINGS_DIR, key + ".json")


def _load(ws, q):
    """Return (state, value or reason): absent / ok / bad."""
    path = settings_path(ws, q.key)
    if not os.path.exists(path):
        return "absent", None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get("key") != q.key or not isinstance(d.get("value"), str):
            raise ValueError("content is not a {key, value} object")
        return "ok", q.validate(d["value"])
    except (OSError, ValueError) as e:
        return "bad", f"{path} is unusable: {e}"


def status(ctx, questions):
    """Fixed-script settings check: an item is done only when every question's answer file exists and passes validation; a bad file is a conflict (not overwritten, the user handles it)."""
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
        return init.Status("missing", "Missing settings: " + ", ".join(missing))
    return init.Status("done", "Settings complete: " + ", ".join(q.key for q in questions))


def write_answers(ctx, pairs):
    """Write the user's answers (the only entry): verify consent first; validate all answers and confirm no target exists before writing one by one with ctx.write_text (no overwrite)."""
    init.require_consent(ctx.consent)
    todo = []
    for q, raw in pairs:
        value = q.validate(raw)
        path = settings_path(ctx.ws, q.key)
        if os.path.exists(path):
            raise init.InitError(f"{path} already exists, not overwriting (idempotent: only fill in what is missing)")
        todo.append((q, path, value))
    for q, path, value in todo:
        init.ensure_outside_git(path)
    for q, path, value in todo:
        ctx.write_text(path, json.dumps({"key": q.key, "value": value}, ensure_ascii=False, indent=2) + "\n")
    return [p for _, p, _ in todo]


def question_item(name, version, questions, question):
    """Build an init item with questions; check looks for answers under <ws>/.herdr-tracks/settings/, apply always refuses (answers only come from the user)."""
    qs = tuple(questions)
    return init.Item(name, version, lambda ctx: status(ctx, qs), question, _no_apply, questions=qs)


def _no_apply(ctx):
    raise init.InitError("A guided item can only be answered by the user in a TTY; init does not write it")


def _pending(ws, home, items):
    """The fixed script finds the questions to ask: [(item, question)]. Only questions without an answer file, in items whose check is missing."""
    ctx = init.Context(ws, home or os.path.expanduser("~"))
    out = []
    for it in items:
        if not it.questions or init.evaluate(it, ctx).state != "missing":
            continue
        out += [(it, q) for q in it.questions if _load(ws, q)[0] == "absent"]
    return out


SKIP = "/skip"
SKIPPED = object()     # return value of _ask_one: the user skipped or input ended (EOF)


def _ask_one(q, inp, out, default=None):
    """Ask one question until a validated answer arrives; on a validation failure only show the reason and ask again (nothing is written). Returns the value, or SKIPPED."""
    out.write(f"\n{q.prompt}\n  Help: {q.help}\n")
    if q.explicit_consent:
        default = None
        out.write("  Must be typed by hand, Enter is not consent\n")
    if default is not None:
        out.write(f"  Default: {default} (press Enter to use it)\n")
    out.write(f"  Enter {SKIP} to skip (the item stays missing)\n")
    while True:
        out.write("  > ")
        out.flush()
        line = inp.readline()
        if line == "":
            return SKIPPED
        line = line.strip()
        if line == SKIP:
            return SKIPPED
        if line == "" and default is not None:
            line = default
        try:
            return q.validate(line)
        except ValueError as e:
            out.write(f"  Invalid format: {e}. Enter it again, or enter {SKIP} to skip\n")


def is_agent(env=None):
    """HERDR_TRACKS_AGENT set to a non-empty value other than 0/false means an agent environment (#252; shared by init interactive mode and the flag refusal)."""
    environ = os.environ if env is None else env
    return environ.get(AGENT_ENV, "").strip().lower() not in ("", "0", "false")


def session(ws, inp, out, home=None, items=None, only=None, env=None):
    """Guided TTY Q&A: ask question by question, preview what will be written and where, write only with consent. Returns {answered, skipped, written}."""
    if is_agent(env):
        raise AgentRefused(f"Refusing interactive answers: {AGENT_ENV} detected (agent environment). Reason: settings can only be typed by the user, the agent must not answer for the user or apply defaults. "
                           "Example fix: relay the pending questions to the user (running without a TTY lists them) and ask the user to run this in a terminal: " + answer_command(ws))
    if not (hasattr(inp, "isatty") and inp.isatty()):
        raise NotInteractive("Refusing to ask: input is not a TTY. Reason: answers can only be typed by the user in a terminal (TTY); pipes, files and agents cannot answer for the user. "
                             "Example fix: ask the user to run this in a terminal: " + answer_command(ws))
    ws = os.path.abspath(ws)
    home = home or os.path.expanduser("~")
    answers, skipped = [], []
    for it, q in _pending(ws, home, init.items() if items is None else items):
        value = _ask_one(q, inp, out, default_for(q, ws))
        if value is SKIPPED:
            skipped.append(q.id)
        else:
            answers.append((q, value))
    res = {"answered": [q.id for q, _ in answers], "skipped": skipped, "written": []}
    if not answers:
        return res
    out.write("\nWill write:\n")
    for q, v in answers:
        out.write(f"  {settings_path(ws, q.key)}  <-  {v}\n")
    out.write("Write these changes? [y/N] ")
    out.flush()
    ok = inp.readline().strip().lower() in ("y", "yes")
    if ok:
        res["written"] = write_answers(init.Context(ws, home, True), answers)
    return res



def pending_list(ws, home=None, items=None):
    """List of pending questions (for output without a TTY): a default is only a hint and is never taken as an answer."""
    ws = os.path.abspath(ws)
    its = init.items() if items is None else items
    return [{"item": it.name, "id": q.id, "key": q.key, "prompt": q.prompt, "help": q.help, "default": default_for(q, ws),
             "path": settings_path(ws, q.key)} for it, q in _pending(ws, home, its)]


def answer_command(ws):
    return f"python3 -I herdr-tracks/init/guided.py --ws {ws}"


def render_pending(ws, rows, command=None):
    if not rows:
        return "No pending questions: all settings are complete."
    lines = [f"Pending questions ({len(rows)}). There is no TTY here: nothing is guessed, no default is applied, and nothing was written."]
    for r in rows:
        lines.append(f"- [{r['item']}] {r['id']}: {r['prompt']}")
        lines.append(f"    Help: {r['help']}")
        if r["default"] is not None:
            lines.append(f"    Default (reference only, never applied automatically): {r['default']}")
        lines.append(f"    Answer will be stored at: {r['path']}")
    lines.append(f"The user must run and answer this in a terminal (TTY): {command or answer_command(ws)}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Guided setup: a fixed script checks, and when something is missing asks the user question by question in a TTY; without a TTY it only prints the pending list. "
                                 "No flag can supply an answer or a default.")
    ap.add_argument("--ws", required=True, help="<name>_ws workspace root")
    ap.add_argument("--home", default=os.path.expanduser("~"), help="home directory that holds the agent settings (used when checking items)")
    ap.add_argument("--only", action="append", help="process only this item (repeatable)")
    ap.add_argument("--config", help="herdr-tracks config file; some questions look up a suggested default by querying the repo read-only, and the account comes from [forge.accounts] (without it nothing is queried and no default is offered)")
    ap.add_argument("--json", action="store_true", help="without a TTY, print the pending list as JSON")
    a = ap.parse_args(argv)
    if a.config:
        os.environ["HERDR_TRACKS_CONFIG"] = os.path.abspath(a.config)
    try:
        ws = os.path.abspath(a.ws)
        if not os.path.isdir(ws):
            raise init.InitError(f"ws does not exist: {ws}")
        init.ensure_outside_git(ws)
        items = init.items()
        if a.only:
            unknown = [n for n in a.only if n not in {i.name for i in items}]
            if unknown:
                raise init.InitError("Items not found: " + ", ".join(unknown))
            items = [i for i in items if i.name in a.only]
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            rows = pending_list(ws, a.home, items)
            code = EXIT_PENDING if rows else 0
            if a.json:
                print(json.dumps({"ws": ws, "pending": rows, "exit_code": code, "answer_with": answer_command(ws)},
                                 ensure_ascii=False))
            else:
                print(render_pending(ws, rows))
            return code
        res = session(ws, sys.stdin, sys.stdout, home=a.home, items=items)
    except init.InitError as e:
        print(f"guided: {e}", file=sys.stderr)
        return EXIT_REFUSED
    print(f"Wrote {len(res['written'])} settings; skipped {len(res['skipped'])} questions.")
    return EXIT_PENDING if res["skipped"] or (res["answered"] and not res["written"]) else 0


if __name__ == "__main__":
    sys.exit(main())
