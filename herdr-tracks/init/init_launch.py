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
        raise LaunchError(f"{what} must be a non-empty path")
    if CONTROL.search(value):
        raise LaunchError(f"{what} must not contain line breaks, tabs or other control characters")
    p = os.path.abspath(value)
    for flag in CONSENT_FLAGS:
        if flag in p:
            raise LaunchError(f"{what} must not contain {flag}: the launcher never prepares a consent flag")
    return p


def build_command(ws, config=None, clone=None):
    """The single-line init command, with absolute paths and shell-safe quoting. Read-only; raises LaunchError on unsafe input."""
    init_py = os.path.join(_path(clone or CLONE, "clone"), "herdr-tracks", "init", "init.py")
    parts = ["python3", "-I", init_py, "--ws", _path(ws, "--ws")]
    if config is not None:
        parts += ["--config", _path(config, "--config")]
    cmd = " ".join(shlex.quote(p) for p in parts)
    if CONTROL.search(cmd) or any(f in cmd for f in CONSENT_FLAGS):      # defense in depth: never hand out an unsafe line
        raise LaunchError("refusing to build a command that contains a control character or a consent flag")
    return cmd


def subprocess_run(argv):
    try:
        p = subprocess.run(["herdr", *argv], capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise HerdrUnavailable(f"cannot run herdr ({type(e).__name__})") from e
    return p.returncode, (p.stdout if p.returncode == 0 else (p.stderr or p.stdout))


class Herdr:
    def __init__(self, run, workspace):
        self.run, self.workspace = run, workspace

    def call(self, *args):
        for a in args:
            if CONTROL.search(str(a)):
                raise HerdrUnavailable("refusing to send a control character to herdr")
        try:
            rc, out = self.run([str(a) for a in args])
        except (OSError, HerdrUnavailable) as e:
            raise HerdrUnavailable(f"cannot run herdr ({type(e).__name__})") from e
        if rc != 0:
            raise HerdrUnavailable(f"herdr {' '.join(map(str, args[:2]))} failed: {(out or '').strip()[:120]}")
        try:
            return json.loads(out)["result"] if (out or "").strip() else {}
        except (ValueError, KeyError, TypeError) as e:
            raise HerdrUnavailable(f"herdr {' '.join(map(str, args[:2]))} returned output that cannot be parsed") from e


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
            raise HerdrUnavailable("the existing init tab has no pane to split")
        r = h.call("pane", "split", "--pane", panes[0], "--direction", "down", "--no-focus")
        pane = (r.get("pane") or {}).get("pane_id")
        if not pane:
            raise HerdrUnavailable("herdr pane split did not return a pane")
        return found["tab_id"], pane, True
    r = h.call("tab", "create", *ws, "--label", TAB_LABEL, "--no-focus")
    pane = (r.get("root_pane") or {}).get("pane_id")
    if not pane:
        raise HerdrUnavailable("herdr tab create did not return a root pane")
    return (r.get("tab") or {}).get("tab_id"), pane, False


def place(cmd, run, workspace):
    """Put cmd on the input line of a plain pane in the init tab (no Enter). Returns {"tab", "pane", "reused"}; raises HerdrUnavailable."""
    if not workspace:
        raise HerdrUnavailable("no herdr workspace known (not inside herdr; pass --workspace or set HERDR_WORKSPACE_ID)")
    if CONTROL.search(cmd):
        raise HerdrUnavailable("refusing to send a command containing a control character")
    h = Herdr(run, workspace)
    tab, pane, reused = _prepare_pane(h)
    h.call("pane", "send-text", pane, cmd)         # literal text only: no newline, so it is never executed
    return {"tab": tab, "pane": pane, "reused": reused}


def main(argv=None, run=None, env=None, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(
        description="Prepare the full init command. By default print it as a single line; with --herdr place it on the input line "
                    "of a plain pane in the `init` tab of the current herdr workspace (without pressing Enter, without taking focus). "
                    "Consent still comes only from the user pressing Enter in the terminal; this script writes nothing and passes no --apply or --yes.",
        allow_abbrev=False)
    ap.add_argument("--ws", required=True, help="<name>_ws workspace root")
    ap.add_argument("--config", help="herdr-tracks config file to pass to init.py")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--print", dest="print_", action="store_true", help="print the single-line command (default)")
    mode.add_argument("--herdr", action="store_true", help="place the command on the input line of a new pane in the `init` tab (no Enter)")
    ap.add_argument("--workspace", help="herdr workspace id (default: HERDR_WORKSPACE_ID)")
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
        print(f"init_launch: herdr is not usable ({e}); printing the command instead", file=err)
        print(cmd, file=out)
        return 0
    print(f"Command placed on the input line of pane {r['pane']} in the `{TAB_LABEL}` tab "
          f"({'reused the existing tab' if r['reused'] else 'created a new tab'}; focus unchanged, Enter not pressed). "
          "Switch to that tab and press Enter to start init.", file=out)
    print(f"Command: {cmd}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
