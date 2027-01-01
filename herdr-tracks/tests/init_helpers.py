import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import _paths  # noqa: F401
import init  # noqa: E402


def snapshot(root):
    snap = {}
    for base, dirs, files in os.walk(root):
        for d in dirs:
            snap[os.path.relpath(os.path.join(base, d), root)] = "dir"
        for f in files:
            p = os.path.join(base, f)
            with open(p, "rb") as fh:
                snap[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()
    return snap


def state_file(ws):
    path = os.path.join(ws, ".box", "coord", "state.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def install_harness(ws):
    import ws_harness
    for rel, kind, want in ws_harness.entries(ws):
        p = os.path.join(ws, rel)
        if os.path.lexists(p):
            continue
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if kind == "link":
            os.symlink(want, p)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(want)
            if kind == "app-exec":
                os.chmod(p, 0o755)
    with open(os.path.join(ws, ws_harness.MANIFEST), "w", encoding="utf-8") as f:
        f.write(ws_harness.manifest_text(ws))


def codex_hook_records(ws):
    import json
    path = os.path.join(os.path.realpath(ws), ".codex", "hooks.json")
    with open(path, encoding="utf-8") as f:
        groups = json.load(f)["hooks"]["PreToolUse"]
    out = {}
    for i, group in enumerate(groups):
        for j, hook in enumerate(group["hooks"]):
            identity = {"event_name": "pre_tool_use", "matcher": group["matcher"], "hooks": [{"async": False, **hook}]}
            raw = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            out[f"{path}:pre_tool_use:{i}:{j}"] = "sha256:" + hashlib.sha256(raw.encode()).hexdigest()
    return out


def trust_codex_hooks(home, ws):
    path = os.path.join(home, ".codex", "config.toml")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            text = f.read()
    with open(path, "a", encoding="utf-8") as f:
        for key, digest in codex_hook_records(ws).items():
            if f'[hooks.state."{key}"]' not in text:
                f.write(f'\n[hooks.state."{key}"]\ntrusted_hash = "{digest}"\n')


def use_home(test, home):
    from unittest import mock
    p = mock.patch.dict(os.environ, {"HOME": home})
    p.start()
    test.addCleanup(p.stop)


def private_home():
    import isolation
    home = os.path.realpath(os.path.expanduser("~"))
    if home.startswith(isolation.PRIVATE_TMP + os.sep):
        return home
    if not isolation._running:
        return None
    home = isolation.tmpdir()
    use_home(isolation._running[-1], home)
    return home


def trust_home(home, ws):
    import trust
    bdir = os.path.join(home, ".trust-backup")
    for path in trust.ws_targets(ws):
        trust.apply(home, trust.plan(home, path, trust.ws_kinds(ws, path)), backup_dir=bdir)
    trust_codex_hooks(home, ws)


def complete_marker(ws, skill_version=None, drop=(), states=None, versions=None, home=None, lint_since=1000000):
    import json
    os.makedirs(os.path.join(ws, ".herdr-tracks"), exist_ok=True)
    if "ws-harness" not in drop and (states or {}).get("ws-harness", "done") == "done":
        install_harness(ws)
    if home:
        trust_home(home, ws)
    if os.path.isfile(os.path.join(ws, ".codex", "hooks.json")):
        default_home = private_home()
        if default_home:
            trust_codex_hooks(default_home, ws)
    rows = {}
    for it in init.items():
        if it.name in drop:
            continue
        st = (states or {}).get(it.name, "done")
        rows[it.name] = {"version": (versions or {}).get(it.name, it.version), "state": st,
                         "completed_at": "2026-01-01T00:00:00+00:00" if st == "done" else None}
    body = {"schema": init.SCHEMA, "skill_version": skill_version or init.skill_version(), "items": rows,
            "updated_at": "2026-01-01T00:00:00+00:00"}
    with open(init.marker_path(ws), "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, indent=2)
    setting = os.path.join(ws, ".herdr-tracks", "settings", "issue_lint_since.json")
    if lint_since is not None and not os.path.exists(setting):
        os.makedirs(os.path.dirname(setting), exist_ok=True)
        with open(setting, "w", encoding="utf-8") as f:
            json.dump({"key": "issue_lint_since", "value": str(lint_since)}, f)
    return init.marker_path(ws)


def topic_record(ws, number=7, body="", comments=(), single=True, box=None):
    import json
    from unittest.mock import patch
    from test_coordinator_cli import CFG, cli

    data = {"number": number, "body": body, "labels": [], "comments": comments}
    with tempfile.NamedTemporaryFile(mode="w", suffix=".toml", encoding="utf-8") as config, patch.dict(os.environ):
        config.write(CFG)
        config.flush()
        os.environ.pop("HERDR_TRACKS_AGENT", None)
        rc, out = cli(["topic", "--config", config.name, "--ws", str(ws), "--issue", str(number),
                       *(["--box", str(box)] if box else []),
                       "--single", "yes" if single else "no", "--reason", "單一需求" if single else "兩項需求"],
                      gh=lambda *args: json.dumps(data))
        if rc:
            raise AssertionError(out)


CHAIN_ACCOUNTS = {"lead": "lead-acct", "builder": "bld", "test_writer": "tw", "acceptance": "acc", "final_reviewer": "fin"}
CHAIN_CFG = {"forge": {"accounts": dict(CHAIN_ACCOUNTS)}}
CHAIN_TOML = "[forge.accounts]\n" + "".join(f'{k} = "{v}"\n' for k, v in CHAIN_ACCOUNTS.items())
FAKE_GH = '#!/bin/sh\nif [ "$1 $2" = "auth token" ]; then echo fake-token; exit 0; fi\nexit 1\n'
EMPTY_GH = """#!/bin/sh
case "$1 $2" in
"auth token") echo "$4" ;;
"api user") echo "$GH_TOKEN" ;;
"issue view") echo '{"body":"","labels":[],"comments":[]}' ;;
"pr list") echo '[]' ;;
*) exit 1 ;;
esac
"""


def fake_gh_env(root, script=FAKE_GH):
    d = os.path.join(root, "fake-gh-bin")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "gh")
    with open(p, "w", encoding="utf-8") as f:
        f.write(script)
    os.chmod(p, 0o755)
    return dict(os.environ, PATH=d + os.pathsep + os.environ.get("PATH", ""))


INDEPENDENT_ISSUE_GH = '''#!/bin/sh
case "$1 $2" in
"auth token") printf 'fake-%s\\n' "$4"; exit 0 ;;
"api user") printf '%s\\n' "${GH_TOKEN#fake-}"; exit 0 ;;
"issue view") printf '{"body":"","labels":[],"comments":%s}\\n' "${FAKE_ISSUE_COMMENTS:-[]}"; exit 0 ;;
"pr list") echo '[]'; exit 0 ;;
"api graphql")
  for arg in "$@"; do
    case "$arg" in number=*) number=${arg#number=} ;; esac
  done
  [ -n "$number" ] || exit 1
  printf '{"data":{"repository":{"issue":{"number":%s,"state":"OPEN","title":"t","body":"",' "$number"
  printf '"blockedBy":{"nodes":[]},"subIssues":{"nodes":[]}}}}}\\n'
  exit 0 ;;
esac
exit 1
'''


def fake_gh_login():
    import use_check
    from unittest import mock
    root = tempfile.mkdtemp()
    unittest.addModuleCleanup(shutil.rmtree, root, True)
    for p in (mock.patch.object(use_check, "gh_logged_in", lambda acct, host: True),
              mock.patch.dict(os.environ, {"PATH": fake_gh_env(root, INDEPENDENT_ISSUE_GH)["PATH"]})):
        p.start()
        unittest.addModuleCleanup(p.stop)


def fake_gh_cli():
    from unittest import mock
    root = unittest.enterModuleContext(tempfile.TemporaryDirectory())
    unittest.enterModuleContext(mock.patch.dict(os.environ, PATH=fake_gh_env(root, INDEPENDENT_ISSUE_GH)["PATH"]))


_SLEEP = time.sleep
DISPATCH_FLAGS = {"--config": 1, "--issue": 1, "--slug": 1, "--ws": 1, "--cwd": 1, "--base": 1, "--branch-type": 1,
                  "--box": 1, "--no-behavior": 0}


def dispatched(test, argv, home=None, docker=None):
    import contextlib
    import io
    import json
    from unittest import mock

    import coordinator
    import isolation
    import lead_run
    from test_lead_run import GOOD_ISSUE

    import launch_env
    from pathlib import Path
    import tomllib
    ws = argv[argv.index("--ws") + 1]
    config = Path(argv[argv.index("--config") + 1])
    text = config.read_text()
    if "coordinator" not in tomllib.loads(text):
        text += '\n[coordinator]\nname="coord-main"\n'
    config.write_text(launch_env.prepare(test, text, ws))
    if home:
        launch_env.configured(config.read_text(), ws, home)
    state = state_file(ws)
    if os.path.exists(state):
        return
    boxes = [value for flag, value in zip(argv, argv[1:]) if flag == "--box"]
    box = boxes[-1] if boxes else None
    topic_record(ws, int(argv[argv.index("--issue") + 1]), body=GOOD_ISSUE, box=box)
    args = []
    for i, word in enumerate(argv):
        if word in DISPATCH_FLAGS:
            args += argv[i:i + 1 + DISPATCH_FLAGS[word]]
    gh = fake_gh_env(isolation.tmpdir(), INDEPENDENT_ISSUE_GH)["PATH"]
    out = io.StringIO()

    external = subprocess.run

    def run(command, **kw):
        if command[0] == "docker" and docker:
            return subprocess.CompletedProcess(command, *docker(command[1:]))
        missing = {"show-ref": 1, "ls-remote": 2}.get(command[1]) if command[0] == "git" else None
        if missing:
            return subprocess.CompletedProcess(command, missing, b"", b"")
        if list(command[:3]) == ["gh", "issue", "view"]:
            body = json.dumps({"body": GOOD_ISSUE, "labels": [], "comments": []})
            return subprocess.CompletedProcess(command, 0, body, "")
        return external(command, **kw)

    with (mock.patch.dict(os.environ, PATH=gh), mock.patch("subprocess.run", run), mock.patch("time.sleep", _SLEEP),
          contextlib.redirect_stdout(out), contextlib.redirect_stderr(out)):
        rc = lead_run.main([*args, "--dry-run"], home=home)
        rc = rc or coordinator.main(["dispatch", *args, "--state", state], launcher=lambda *a, **kw: "lead",
                                    run=lambda command: (0, '{"result":{"agents":[],"tabs":[],"panes":[]}}'))
    if rc:
        raise AssertionError(out.getvalue())


class FakeItem:
    def __init__(self, name, filename=None, version=1, conflict=False):
        self.name, self.filename, self.version, self.conflict = name, filename or name + ".txt", version, conflict
        self.applied = 0

    def check(self, ctx):
        p = os.path.join(ctx.ws, ".herdr-tracks", self.filename)
        if self.conflict:
            return init.Status("conflict", "已存在但內容不同", diff="- a\n+ b")
        return init.Status("done" if os.path.exists(p) else "missing", self.filename)

    def apply(self, ctx):
        self.applied += 1
        ctx.write_text(os.path.join(ctx.ws, ".herdr-tracks", self.filename), self.name)

    def item(self):
        return init.Item(self.name, self.version, self.check, f"要建立 {self.filename} 嗎？", self.apply)


class WsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "demo_ws")
        os.makedirs(self.ws)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        use_home(self, self.home)
