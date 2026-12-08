import json
import os
import re
import subprocess

KEY = "target_dir"
DEFAULT = "src"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
RESERVED = frozenset({"worktree", ".worktree", ".box", ".herdr-tracks", ".agents", ".claude", ".codex", ".github"})


def validate(value):
    v = value.strip() if isinstance(value, str) else ""
    if not NAME_RE.match(v) or v in RESERVED or ".." in v:
        raise ValueError(f"the target repo must be a direct subdirectory name of <ws> (letters, digits, . _ -; "
                         f"not {', '.join(sorted(RESERVED))}): {value!r}")
    return v


def is_repo(path):
    if not os.path.isdir(path):
        return False
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        p = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], capture_output=True, text=True, env=env,
                           timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0 and os.path.realpath(p.stdout.strip()) == os.path.realpath(path)


def check_repo(ws, value):
    v = validate(value)
    p = os.path.join(ws, v)
    if not is_repo(p):
        raise ValueError(f"{p} is not the top of a git repo")
    return v


def record_path(ws):
    return os.path.join(ws, ".herdr-tracks", "settings", KEY + ".json")


def name(ws):
    p = record_path(ws)
    if not os.path.exists(p):
        return DEFAULT
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    if not isinstance(d, dict) or d.get("key") != KEY:
        raise ValueError(f"{p} is not a {KEY} record")
    return validate(d.get("value"))


def path(ws):
    return os.path.join(ws, name(ws))


def suggest(ws):
    return DEFAULT if is_repo(os.path.join(ws, DEFAULT)) else None
