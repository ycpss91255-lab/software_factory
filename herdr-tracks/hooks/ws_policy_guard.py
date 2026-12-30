import json
import os
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
WS = APP.parents[1]
sys.path.insert(0, str(APP / "shared"))

import path_rules
import policy
import target
import tool_paths
import uncovered
import ws_harness


def worker_tests(args, cwd):
    env = os.environ
    issue = env.get("HERDR_TRACKS_ISSUE", "")
    return (args[:4] == ["-I", "-m", "unittest", "discover"]
            and env.get("HERDR_TRACKS_AGENT") == "1" and env.get("HERDR_TRACKS_AGENT_NAME")
            and env.get("HERDR_TRACKS_WS") == str(WS) and issue.isdecimal()
            and cwd.resolve().is_relative_to(WS / "worktree" / issue))


def installed(args, cwd):
    if args[:1] == ["-I"]:
        args = args[1:]
    if not args or args[0].startswith("-"):
        return False
    script = (cwd / args[0]).resolve()
    if script.is_relative_to(APP) and script.suffix == ".py":
        rel = str(script.relative_to(WS))
        return ws_harness._untouched(str(WS), rel, ws_harness.load_manifest(str(WS)).get(rel))
    source = tool_paths.source_root()
    return bool(source and script in (Path(source) / "init" / name for name in ("init.py", "guided.py")))


def shell_allowed(command, cwd, writable, pol, ctx):
    segments, separators, balanced = policy._scan_seps(policy._TOKEN_SUBST.sub("<tok>", command))
    if not balanced or not command.strip():
        return False
    for index, segment in enumerate(segments):
        if not segment.strip():
            continue
        _, body = policy._assignments(segment.strip())
        words = uncovered._tokens(body)
        if not words:
            return False
        prog, *args = words
        redirects = uncovered._find_redirects(body, words) if prog == "find" else set()
        if redirects is None:
            return False
        reads, writes, problem = uncovered._targets(args, prog, strict=False, redirects=redirects)
        if problem or not all(writable(path, cwd) for path in writes):
            return False
        if prog == "cd":
            if len(args) != 1 or separators[index:index + 1] != ["&&"] or args[0].startswith("-"):
                return False
            paths = uncovered._resolve(args[0], str(cwd))
            if not paths or len(paths) != 1:
                return False
            cwd = Path(paths[0])
        elif prog in ("python", "python3"):
            if not worker_tests(args, cwd) and not installed(args, cwd):
                return False
        elif prog in ("git", "gh", "herdr"):
            if policy.decide_command(pol, "coordinator", segment.strip(), ctx, str(cwd))[0] != "allow":
                return False
        elif prog not in uncovered.READ_ONLY | uncovered.LOCAL_WRITE:
            return False
        elif prog in ("cp", "mv", "ln"):
            if any(a.startswith("-") and not a.startswith("--") and "t" in a and a != "-t" for a in args):
                return False
            if prog == "ln" and not all(writable(path, cwd) for path in reads):
                return False
    return True


def allowed(event):
    cwd = Path(event["cwd"])
    if not cwd.is_absolute():
        return False
    pol = policy.load(policy.config_file(path_rules.configured_paths()))
    ctx = dict(ws=str(WS), target=target.path(str(WS)), box=str(WS / ".box"))
    roots = policy._roots(pol["paths"]["deny_write"], ctx)

    def writable(path, base):
        paths = uncovered._resolve(path, str(base)) if path else None
        return bool(paths) and not any(uncovered._in(p, roots) for p in paths)

    tool, data = event["tool_name"], event["tool_input"]
    if tool in ("Bash", "Monitor"):
        return shell_allowed(data["command"], cwd, writable, pol, ctx)
    path = data.get("notebook_path" if tool == "NotebookEdit" else "file_path")
    return bool(path) and writable(path, cwd) and not uncovered._in(str((cwd / path).resolve()), roots)


if __name__ == "__main__":
    try:
        if allowed(json.load(sys.stdin)):
            sys.exit(0)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError):
        pass
    print("禁止直接寫入 .herdr-tracks 等政策保護路徑，或無法確認寫入目標。請用 init、引導式設定或固定入口，其他寫入請明列路徑。", file=sys.stderr)
    sys.exit(2)
