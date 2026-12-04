"""init 介面語系（#298）的固定情境：用公開介面跑一輪互動、dry-run、錯誤訊息、init_launch 與沙箱訊息，回傳 {情境名: 輸出文字}。
路徑以 <WS>、<HOME>、<TMP> 取代，skill 版本以 <VERSION> 取代（VERSION 升版不影響黃金檔），輸出可直接與英文黃金檔（i18n_golden_en.json，取自改動前的程式）比對。
語系只由 HERDR_TRACKS_CONFIG 指向的設定檔 [init] lang 決定；呼叫端負責設定環境變數。"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile

import _paths  # noqa: F401
import init
import guided
import init_launch
import init_templates
import dockerenv
import sandbox

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n_golden_en.json")


class _TTY(io.StringIO):
    def isatty(self):
        return True


def _lower(v):
    v = v.strip()
    if not v.isalnum() or not v.islower():
        raise ValueError("lowercase letters and digits only")
    return v


class _Item:
    def __init__(self, name, conflict=False):
        self.name, self.conflict = name, conflict

    def check(self, ctx):
        p = os.path.join(ctx.ws, ".herdr-tracks", self.name + ".txt")
        if self.conflict:
            return init.Status("conflict", "differs", diff="- a\n+ b")
        return init.Status("done" if os.path.exists(p) else "missing", self.name + ".txt")

    def apply(self, ctx):
        ctx.write_text(os.path.join(ctx.ws, ".herdr-tracks", self.name + ".txt"), self.name)


def _registry():
    a, b, c = _Item("alpha"), _Item("beta"), _Item("gamma", conflict=True)
    q = guided.Question("qa", "key_a", "Question A?", "Help A", _lower, default="dflt")
    return [init.Item("alpha", 1, a.check, "Create alpha?", a.apply),
            init.Item("beta", 1, b.check, "Create beta?", b.apply, explicit_consent=True),
            init.Item("gamma", 1, c.check, "Create gamma?", c.apply),
            guided.question_item("pair", 1, [q], "Answer pair?")]


def _err(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"
    return "(no error)"


def _cli(fn, argv, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(argv, **kw)
    return f"code={code}\nstdout:\n{out.getvalue()}stderr:\n{err.getvalue()}"


def _git_repo(path):
    os.makedirs(path)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", "-C", path, *args], check=True, capture_output=True, env=env)


def scenarios():
    tmp = tempfile.mkdtemp()
    try:
        ws = os.path.join(tmp, "demo_ws")
        home = os.path.join(tmp, "home")
        os.makedirs(ws)
        os.makedirs(home)
        out = {}
        reg = _registry()
        plan = init.run(ws, dry_run=True, registry=reg, home=home)
        rows = guided.pending_list(ws, home, reg)
        out["dry_run"] = init.render(plan) + "\n\n" + guided.render_pending(ws, rows, init.interactive_command(ws))
        buf = io.StringIO()
        init.interact(ws, _TTY("\nzz\nn\nBAD!\nabc\n\n"), buf, home=home, registry=_registry(), env={})
        out["interact"] = buf.getvalue()
        ws2 = os.path.join(tmp, "ws2")
        os.makedirs(ws2)
        buf = io.StringIO()
        guided.session(ws2, _TTY("\ny\n"), buf, home=home, items=_registry(), env={})
        out["guided_session"] = buf.getvalue() + "\n" + guided.render_pending(ws2, [])
        repo = os.path.join(tmp, "repo")
        _git_repo(repo)
        errs = [
            _err(init.require_consent, None),
            _err(init.register, init.Item("Bad", 1, len, "q?", len), []),
            _err(init.register, init.Item("ok", 0, len, "q?", len), []),
            _err(init.register, init.Item("ok", 1, None, "q?", len), []),
            _err(init.register, init.Item("ok", 1, len, " ", len), []),
            _err(init.run, os.path.join(tmp, "nope")),
            _err(init.run, ws, registry=_registry(), only=["zzz"]),
            _err(init.ensure_outside_git, os.path.join(repo, "x")),
            _err(guided.validate_questions, [guided.Question("Q", "k", "p", "h", _lower)]),
            _err(guided.validate_questions, [guided.Question("q", "k", "p", "h", _lower, default="x", explicit_consent=True)]),
            _err(guided.settings_path, ws, "../x"),
            _err(init.interact, ws, _TTY(""), io.StringIO(), registry=_registry(), env={"HERDR_TRACKS_AGENT": "1"}),
            _err(init.interact, ws, io.StringIO(""), io.StringIO(), registry=_registry(), env={}),
            _err(guided.session, ws, io.StringIO(""), io.StringIO(), env={}),
        ]
        out["errors"] = "\n".join(errs)
        out["templates"] = init_templates.render(init_templates.run(repo, base="main")) + "\n" + _err(init_templates.run, os.path.join(tmp, "nope2"))

        def ok_run(argv):
            if argv[:2] == ["tab", "list"]:
                return 0, json.dumps({"result": {"tabs": []}})
            if argv[:2] == ["tab", "create"]:
                return 0, json.dumps({"result": {"tab": {"tab_id": "t1"}, "root_pane": {"pane_id": "p1"}}})
            return 0, json.dumps({"result": {}})

        def bad_run(argv):
            return 1, "boom"

        out["launch"] = "\n".join([
            _cli(init_launch.main, ["--ws", ws, "--herdr", "--workspace", "w1"], run=ok_run),
            _cli(init_launch.main, ["--ws", ws, "--herdr", "--workspace", "w1"], run=bad_run),
            _cli(init_launch.main, ["--ws", "bad\nws"]),
        ])
        bad_cfgs = [{"sandbox": []}, {"sandbox": {"mounts": 1}}, {"sandbox": {"enabled": "yes"}}, {"sandbox": {"enabled": True}},
                    {"sandbox": {"base_image": "Bad Image"}}, {"sandbox": {"extra_packages": ["docker"]}},
                    {"sandbox": {"extra_packages": ["BAD!"]}}]
        lines = [_err(sandbox.load_config, c) for c in bad_cfgs]
        lines += [str(sandbox.consent_problem(ws, {"ID": "a", "Name": "b", "DockerRootDir": "c"}, {})),
                  _err(sandbox.validate_consent_answer, "y")]

        def no_docker(argv):
            raise OSError("no docker")

        res = sandbox.preflight({"sandbox": {"enabled": True, "base_image": "proj:devel"}}, ws, run=no_docker, env={})
        lines += [json.dumps(sandbox.blocked_payload(res, issue=5), ensure_ascii=False, sort_keys=True)]
        lines += [_err(dockerenv.guard_args, a) for a in (["-H", "x", "ps"], ["run", "--privileged", "img"], ["run", "-v", "/var/run/docker.sock:/s", "img"],
                                                          ["run", "--pid", "host", "img"], ["build", "."], [1])]
        out["sandbox"] = "\n".join(lines)
        text = {}
        for k, v in out.items():
            v = v.replace(f"(skill version {init.skill_version()})", "(skill version <VERSION>)").replace(f"（skill 版本 {init.skill_version()}）", "（skill 版本 <VERSION>）")
            for p, tok in ((init_launch.CLONE, "<CLONE>"), (ws2, "<WS2>"), (ws, "<WS>"), (home, "<HOME>"), (tmp, "<TMP>")):
                v = v.replace(os.path.realpath(p), tok).replace(p, tok)
            text[k] = v
        return text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    print(json.dumps(scenarios(), ensure_ascii=False, indent=1))
