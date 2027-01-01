import json
import os
import subprocess
import tomllib
from pathlib import Path
from unittest.mock import patch

import isolation
from init_helpers import complete_marker, private_home, trust_home


def tools(root):
    for name in ("claude", "agy", "codex", "herdr"):
        path = Path(root, name)
        if not path.exists():
            path.write_text("#!/bin/sh\nexit 0\n")
            path.chmod(0o755)


def configured(text, ws, home=None):
    import trust
    ws = Path(ws)
    home = home or private_home()
    cfg = tomllib.loads(text)
    if "host" not in cfg["forge"]:
        text = text.replace("[forge]", '[forge]\nhost="github.com"')
    if "ws_dir" not in cfg.get("workspace", {}):
        entry = f"[workspace]\nws_dir={json.dumps(str(ws))}\n"
        text = text.replace("[workspace]\n", entry) if "workspace" in cfg else text + "\n" + entry
    if "trust" not in cfg:
        text += "\n[trust]\nauto_worktrees=true\n"
    marker = ws / ".herdr-tracks/init.json"
    if not marker.exists():
        complete_marker(str(ws))
    data = json.loads(marker.read_text())
    data["items"]["trust"]["paths"] = trust.ws_targets(str(ws))
    marker.write_text(json.dumps(data))
    trust_home(home, str(ws))
    trust.apply(home, trust.plan(home, str(ws / "src"), ["codex"]), backup_dir=str(ws / ".trust-backup"))
    hook = ws / ".herdr-tracks/app/hooks/gh_explicit_account.py"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.touch()
    (ws / "src/.git").mkdir(parents=True, exist_ok=True)
    return text


def commands(run, base="main", repo="o/r"):
    def invoke(argv, **kwargs):
        cmd = list(map(str, argv))
        if cmd[:2] in (["git", "show-ref"], ["git", "ls-remote"]) and kwargs.get("cwd"):
            git = Path(kwargs["cwd"], ".git")
            if git.is_dir() and not (git / "HEAD").exists():
                return subprocess.CompletedProcess(argv, 1 if cmd[1] == "show-ref" else 2, b"", b"")
        if cmd[0] == "ssh" and "runner" in cmd and "-G" in cmd:
            out = "hostname runner\nuser test"
        elif cmd[0] == "ssh" and "runner" in cmd and cmd[-1].startswith("for t in "):
            out = ""
        elif cmd[:3] == ["git", "--no-optional-locks", "-C"]:
            out = {"rev-parse": base, "status": "", "worktree": f"worktree {cmd[3]}\nbranch refs/heads/{base}",
                   "remote": f"https://github.com/{repo}.git"}.get(cmd[4])
        elif cmd[:3] == ["gh", "auth", "token"] and "--hostname" in cmd:
            out = "fake-" + cmd[cmd.index("--user") + 1]
        elif cmd[:3] == ["gh", "repo", "view"] and "viewerPermission" in cmd:
            token = kwargs.get("env", {}).get("GH_TOKEN", "")
            out = json.dumps({"viewerPermission": "MAINTAIN" if token.endswith(("adm", "admin")) else "WRITE"})
        elif cmd[:3] == ["gh", "repo", "view"] and "defaultBranchRef" in cmd:
            out = base
        elif cmd[:2] == ["gh", "api"] and cmd[2] == f"repos/{repo}":
            out = '{"allow_merge_commit":true,"delete_branch_on_merge":true}'
        elif cmd[:2] == ["gh", "api"] and "/rules/branches/" in cmd[2]:
            out = json.dumps([{"type": "pull_request"}, {"type": "non_fast_forward"},
                              {"type": "merge_queue", "parameters": {"merge_method": "MERGE"}}])
        elif cmd[:3] in (["gh", "api", f"repos/{repo}/rulesets"], ["gh", "api", "-i"], ["gh", "auth", "status"]):
            out = "[]"
        else:
            out = None
        if out is None:
            return run(argv, **kwargs)
        return subprocess.CompletedProcess(argv, 0, out, "")
    return invoke


def prepare(test, text, ws, home=None):
    root = isolation.tmpdir()
    tools(root)
    fallback = isolation.tmpdir()
    gh = Path(fallback, "gh")
    gh.write_text("#!/bin/sh\nexit 0\n")
    gh.chmod(0o755)
    path = os.pathsep.join((root, os.environ["PATH"], fallback))
    test.enterContext(patch.dict(os.environ, PATH=path))
    cfg = tomllib.loads(text)
    base = cfg.get("workspace", {}).get("default_branch", "main")
    test.enterContext(patch("subprocess.run", commands(subprocess.run, base, cfg["forge"]["repo"])))
    return configured(text, ws, home)
