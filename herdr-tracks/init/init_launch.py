#!/usr/bin/env python3
"""init_launch (#292, "flow A"): prepare the full init command so the user does not have to paste a long line.

The agent runs a dry-run and reads the plan out, then runs this script. It only computes the command
(`python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --config <config>`, absolute paths, shell-safe quoting)
and either prints it as a single line (--print, the default) or places it on the input line of a plain pane
in the `init` tab of the current herdr workspace WITHOUT pressing Enter (--herdr). The user switches to that
tab and presses Enter themselves: consent still comes only from terminal input (#275, #277, #290).

Hard guarantees, enforced in code and covered by tests:
  - this script writes no settings; the command never contains --apply or --yes, and never contains a line break or control character
  - the only herdr text input is `herdr pane send-text` (no `pane run`, no key presses, so Enter is never sent)
  - nothing steals focus: tabs and panes are created with --no-focus and no focus command is issued
  - an existing `init` tab is reused (a new plain pane is split into it; existing panes are never typed into)
  - if herdr is unavailable or any call fails, the command is only printed (exit code 0) and the reason goes to stderr
It may run in a HERDR_TRACKS_AGENT environment because it only prepares the command; the policy that denies
init.py with --apply or --yes for agents is unchanged.

Usage: init_launch.py --ws <ws> [--config <config>] [--print | --herdr] [--workspace <herdr workspace id>]
Exit codes: 0 command printed or placed in the tab (including the fallback to printing); 2 invalid input.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shared"))  # shared code (#287)
from init_i18n import current_lang, tr as _tr  # noqa: E402

_LANG = [None]          # set by main from --config, so messages follow [init] lang even though this script does not export HERDR_TRACKS_CONFIG


def tr(msg_key, /, **kw):
    return _tr(msg_key, _lang=_LANG[0], **kw)


TAB_LABEL = "init"
CLONE = os.path.abspath(os.path.join(HERE, "..", ".."))        # <clone>/herdr-tracks/init/init_launch.py
CONSENT_FLAGS = ("--apply", "--yes")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class LaunchError(Exception):
    pass


class HerdrUnavailable(Exception):
    pass


def _path(value, what):
    if not isinstance(value, str) or not value.strip():
        raise LaunchError(tr("launch.empty_path", what=what))
    if CONTROL.search(value):
        raise LaunchError(tr("launch.control_path", what=what))
    p = os.path.abspath(value)
    for flag in CONSENT_FLAGS:
        if flag in p:
            raise LaunchError(tr("launch.flag_path", what=what, flag=flag))
    return p


def build_command(ws, config=None, clone=None):
    """The single-line init command, with absolute paths and shell-safe quoting. Read-only; raises LaunchError on unsafe input."""
    init_py = os.path.join(_path(clone or CLONE, "clone"), "herdr-tracks", "init", "init.py")
    parts = ["python3", "-I", init_py, "--ws", _path(ws, "--ws")]
    if config is not None:
        parts += ["--config", _path(config, "--config")]
    cmd = " ".join(shlex.quote(p) for p in parts)
    if CONTROL.search(cmd) or any(f in cmd for f in CONSENT_FLAGS):      # defense in depth: never hand out an unsafe line
        raise LaunchError(tr("launch.unsafe_command"))
    return cmd


def subprocess_run(argv):
    try:
        p = subprocess.run(["herdr", *argv], capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise HerdrUnavailable(tr("launch.cannot_run", error=type(e).__name__)) from e
    return p.returncode, (p.stdout if p.returncode == 0 else (p.stderr or p.stdout))


class Herdr:
    def __init__(self, run, workspace):
        self.run, self.workspace = run, workspace

    def call(self, *args):
        for a in args:
            if CONTROL.search(str(a)):
                raise HerdrUnavailable(tr("launch.control_arg"))
        try:
            rc, out = self.run([str(a) for a in args])
        except (OSError, HerdrUnavailable) as e:
            raise HerdrUnavailable(tr("launch.cannot_run", error=type(e).__name__)) from e
        if rc != 0:
            raise HerdrUnavailable(tr("launch.call_failed", cmd=' '.join(map(str, args[:2])), error=(out or '').strip()[:120]))
        try:
            return json.loads(out)["result"] if (out or "").strip() else {}
        except (ValueError, KeyError, TypeError) as e:
            raise HerdrUnavailable(tr("launch.unparsable", cmd=' '.join(map(str, args[:2])))) from e


def _is_init_tab(label):
    parts = (label or "").split()           # herdr may put an icon before the label
    return bool(parts) and parts[-1] == TAB_LABEL


def _prepare_pane(h):
    """Return (tab_id, pane_id, reused): a plain pane in the `init` tab, never stealing focus."""
    ws = ["--workspace", h.workspace]
    tabs = h.call("tab", "list", *ws).get("tabs", [])
    found = next((t for t in tabs if _is_init_tab(t.get("label"))), None)
    if found:
        panes = [p["pane_id"] for p in h.call("pane", "list", *ws).get("panes", []) if p.get("tab_id") == found["tab_id"]]
        if not panes:
            raise HerdrUnavailable(tr("launch.no_pane"))
        r = h.call("pane", "split", "--pane", panes[0], "--direction", "down", "--no-focus")
        pane = (r.get("pane") or {}).get("pane_id")
        if not pane:
            raise HerdrUnavailable(tr("launch.split_no_pane"))
        return found["tab_id"], pane, True
    r = h.call("tab", "create", *ws, "--label", TAB_LABEL, "--no-focus")
    pane = (r.get("root_pane") or {}).get("pane_id")
    if not pane:
        raise HerdrUnavailable(tr("launch.create_no_pane"))
    return (r.get("tab") or {}).get("tab_id"), pane, False


def place(cmd, run, workspace):
    """Put cmd on the input line of a plain pane in the init tab (no Enter). Returns {"tab", "pane", "reused"}; raises HerdrUnavailable."""
    if not workspace:
        raise HerdrUnavailable(tr("launch.no_workspace"))
    if CONTROL.search(cmd):
        raise HerdrUnavailable(tr("launch.control_command"))
    h = Herdr(run, workspace)
    tab, pane, reused = _prepare_pane(h)
    h.call("pane", "send-text", pane, cmd)         # literal text only: no newline, so it is never executed
    return {"tab": tab, "pane": pane, "reused": reused}


def main(argv=None, run=None, env=None, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    env = os.environ if env is None else env
    pre = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    pre.add_argument("--config")
    config = pre.parse_known_args(sys.argv[1:] if argv is None else argv)[0].config
    _LANG[0] = current_lang(config, env)     # the language comes from [init] lang of --config (or HERDR_TRACKS_CONFIG), #298
    try:
        return _main(argv, run, env, out, err)
    finally:
        _LANG[0] = None


def _main(argv, run, env, out, err):
    ap = argparse.ArgumentParser(description=tr("launch.description"), allow_abbrev=False)
    ap.add_argument("--ws", required=True, help=tr("guided.help_ws"))
    ap.add_argument("--config", help=tr("launch.help_config"))
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--print", dest="print_", action="store_true", help=tr("launch.help_print"))
    mode.add_argument("--herdr", action="store_true", help=tr("launch.help_herdr"))
    ap.add_argument("--workspace", help=tr("launch.help_workspace"))
    a = ap.parse_args(argv)
    try:
        cmd = build_command(a.ws, a.config)
    except LaunchError as e:
        print(f"init_launch: {e}", file=err)
        return 2
    if not a.herdr:
        print(cmd, file=out)
        return 0
    try:
        r = place(cmd, run or subprocess_run, a.workspace or env.get("HERDR_WORKSPACE_ID"))
    except HerdrUnavailable as e:
        print("init_launch: " + tr("launch.fallback", error=e), file=err)
        print(cmd, file=out)
        return 0
    print(tr("launch.placed", pane=r['pane'], tab=TAB_LABEL, how=tr("launch.reused") if r['reused'] else tr("launch.created")), file=out)
    print(tr("launch.command", cmd=cmd), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
