import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_accept_replay import DISCOVER, ReplayRepo, red_message
from test_lead_run import make
from test_red_by_tester_chain import CHAIN, chain_drive, val
import herdr_drive as drive


APP = Path(__file__).resolve().parents[1]
TEST = "tests/test_calc.py"


class RemoteRedTest(unittest.TestCase):
    def setUp(self):
        self.repo = ReplayRepo(self)
        root = Path(self.repo.root)
        self.config = root / "config.toml"
        self.runner = root / "runner.py"
        self.log = root / "runs"
        self.local = root / "local"
        self.command = [sys.executable, "-I", str(self.runner)]
        self.env = {**os.environ, "HERDR_TRACKS_CONFIG": str(self.config)}
        self.configure(self.command)

    def configure(self, command):
        self.config.write_text(f"[test]\ncommand = {json.dumps(command)}\n")

    def invoke(self, script, *args):
        return subprocess.run(
            [sys.executable, "-I", APP / script, "--worktree", self.repo.wt, *args],
            env=self.env,
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )

    def dispatched_env(self, name):
        root = self.config.parent
        (root / "task.md").write_text("pending")
        (root / "schema.json").write_text("{}")
        agent, typed = {}, []

        def herdr(argv, **kwargs):
            cmd, result = argv[1:], {}
            if cmd[:2] == ["agent", "get"]:
                if not agent:
                    return subprocess.CompletedProcess(argv, 1, "", "no such agent")
                result = {"agent": agent}
            elif cmd[:2] == ["agent", "list"]:
                result = {"agents": [agent] if agent else []}
            elif cmd[:2] == ["pane", "layout"]:
                result = {"layout": {"panes": [{"pane_id": "anchor", "rect": {"width": 80, "height": 30}}]}}
            elif cmd[:2] == ["pane", "split"]:
                result = {"pane": {"pane_id": "p1"}}
            elif cmd[:2] == ["pane", "run"]:
                typed.append(cmd[3])
            elif cmd[:2] == ["agent", "start"]:
                agent.update(name=name, pane_id="p1", agent_status="working", kind="codex")
            return subprocess.CompletedProcess(argv, 0, json.dumps({"result": result}), "")

        argv = ["herdr_drive.py", "--name", name, "--kind", "codex", "--split-in", "anchor",
                "--gh-user", "acct", "--repo", "org/project", "--cwd", str(root), "--ws", str(root),
                "--worktree", self.repo.wt, "--box", str(root / ".box"),
                "--task-file", str(root / "task.md"), "--schema-file", str(root / "schema.json"),
                "--config", str(self.config), "--poll-s", "0"]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(drive.bounded_run, "run", herdr), \
                redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit):
            drive.main()
        command = next(cmd for cmd in typed if "HERDR_TRACKS_AGENT=" in cmd)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        for token in shlex.split(command.split("; cd ")[0]):
            if token.startswith("HERDR_TRACKS_") and "=" in token:
                key, value = token.split("=", 1)
                env[key] = value
        return env

    def test_dispatched_replay_uses_configured_runner(self):
        self.env = self.dispatched_env("sf-i814-tester")
        result = self.replay()
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(self.log.exists(), result.stdout)
        self.assertEqual(self.log.read_text().splitlines(), [f"{TEST} red", f"{TEST} green"])

    def test_dispatched_draft_uses_configured_runner(self):
        self.env = self.dispatched_env("sf-i814-test-writer-r3")
        self.repo.write(TEST, "print('draft-814')\n", self.repo.wt)
        self.runner.write_text("from pathlib import Path\nimport sys\nprint(Path(sys.argv[1]).read_text())\n")
        result = self.draft()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("print('draft-814')", result.stdout)

    def lead_dispatched_env(self, kind, role):
        root = Path(tempfile.mkdtemp(dir=self.config.parent))
        settings = root / "p_ws" / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text("{}")
        chain = {**CHAIN, "chain": {**CHAIN["chain"], "test_writers": ["codex", kind], "acceptance": kind}}
        lead, calls, _ = make(str(root), drive=chain_drive(), resolved=chain, config=str(self.config))
        lead.verify(7)
        argv = next(c for c in calls.calls if f"-{kind}-{role}" in val(c, "--name"))[3:]
        argv[argv.index("--tab"):argv.index("--tab") + 2] = ["--split-in", "anchor"]
        argv[argv.index("--poll-s") + 1] = "0"
        name, agent, typed = val(argv, "--name"), {}, []

        def herdr(call, **kwargs):
            cmd, result, code = call[1:], {}, 0
            if cmd[:2] == ["agent", "get"]:
                result, code = {"agent": agent}, 0 if agent else 1
            elif cmd[:2] == ["agent", "list"]:
                result = {"agents": [agent] if agent else []}
            elif cmd[:2] == ["pane", "layout"]:
                result = {"layout": {"panes": [{"pane_id": "anchor", "rect": {"width": 80, "height": 30}}]}}
            elif cmd[:2] == ["pane", "split"]:
                result = {"pane": {"pane_id": "p1"}}
            elif cmd[:2] == ["pane", "run"]:
                typed.append(cmd[3])
            elif cmd[:2] == ["agent", "start"]:
                agent.update(name=name, pane_id="p1", agent_status="working", kind=kind)
            return subprocess.CompletedProcess(call, code, json.dumps({"result": result}), "")

        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["herdr_drive.py", *argv]), \
                mock.patch.object(drive.bounded_run, "run", herdr), \
                redirect_stdout(out), redirect_stderr(out), self.assertRaises(SystemExit):
            drive.main()
        self.assertTrue(agent, out.getvalue())
        command = next(cmd for cmd in typed if "HERDR_TRACKS_AGENT=" in cmd)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        env.update(token.split("=", 1) for token in shlex.split(command.split("; cd ")[0])
                   if token.startswith("HERDR_TRACKS_") and "=" in token)
        return env

    def test_lead_dispatched_replay_uses_configured_runner_for_every_cli(self):
        for kind in ("claude", "agy"):
            with self.subTest(kind=kind):
                self.setUp()
                self.env = self.lead_dispatched_env(kind, "tester")
                result = self.replay()
                self.assertFalse(self.local.exists(), result.stdout)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.log.read_text().splitlines(), [f"{TEST} red", f"{TEST} green"])

    def test_lead_dispatched_draft_uses_configured_runner_for_every_cli(self):
        for kind in ("claude", "agy"):
            with self.subTest(kind=kind):
                self.setUp()
                self.env = self.lead_dispatched_env(kind, "test-writer")
                self.repo.write(TEST, "print('draft-814')\n", self.repo.wt)
                self.runner.write_text("from pathlib import Path\nimport sys\n"
                                       "print('received', Path(sys.argv[1]).read_text())\nsys.exit(17)\n")
                result = self.draft()
                self.assertIn("received print('draft-814')", result.stdout)
                self.assertEqual(result.returncode, 17, result.stdout)

    def replay(self, red_code=1):
        self.repo.write(TEST, f"from pathlib import Path\nPath({str(self.local)!r}).touch()\n"
                        "import sys\nsys.path.insert(0, str(Path.cwd()))\n"
                        "import unittest, calc\nclass Test(unittest.TestCase):\n"
                        "    def test_add(self):\n        self.assertEqual(calc.add(1, 2), 3)\n",
                        self.repo.wt)
        self.repo.green(self.repo.commit(red_message(DISCOVER), self.repo.wt))
        self.runner.write_text(
            "from pathlib import Path\nimport sys\n"
            "test, = sys.argv[1:]\n"
            "assert 'test_add' in Path(test).read_text()\n"
            "red = 'return 0' in Path('calc.py').read_text()\n"
            f"with Path({str(self.log)!r}).open('a') as log:\n"
            "    print(test, 'red' if red else 'green', file=log)\n"
            f"if red and {red_code} == 7: print('Connection refused', file=sys.stderr)\n"
            f"sys.exit({red_code} if red else 0)\n"
        )
        return self.invoke("tools/accept.py", "--replay", "--branch", "topic",
                           "--base", "base", "--box", self.repo.box)

    def test_replay_routes_both_snapshots_to_configured_runner(self):
        result = self.replay()
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(self.log.exists(), result.stdout)
        self.assertEqual(self.log.read_text().splitlines(), [f"{TEST} red", f"{TEST} green"])

    def test_replay_connection_failure_is_not_red(self):
        result = self.replay(red_code=255)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertTrue(self.log.exists(), result.stdout)
        self.assertIn(f"{TEST} red", self.log.read_text().splitlines())
        self.assertIn("無法執行", result.stdout)

    def test_replay_rejects_connection_exit_7_even_when_green_recovers(self):
        result = self.replay(red_code=7)
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertIn(f"{TEST} red", self.log.read_text().splitlines())
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("無法執行", result.stdout)

    def draft(self, path=TEST):
        entry = "use/run_draft.py"
        self.assertTrue((APP / entry).is_file(), "缺少未提交草稿的執行入口")
        return self.invoke(entry, "--file", path)

    def test_draft_delivers_untracked_content_and_exit_status_without_remote(self):
        self.repo.write(TEST, "print('draft-814')\n", self.repo.wt)
        self.runner.write_text(
            "from pathlib import Path\nimport sys\n"
            "test, = sys.argv[1:]\n"
            "print('received', test, Path(test).read_text())\n"
            "sys.exit(17)\n"
        )
        before = self.repo.state()
        self.assertEqual(self.repo.git("remote", cwd=self.repo.wt), "")
        result = self.draft()
        self.assertIn(f"received {TEST} print('draft-814')", result.stdout)
        self.assertEqual(result.returncode, 17, result.stdout)
        self.assertEqual(self.repo.state(), before)

    def test_draft_rejects_unsafe_or_incomplete_requests_before_execution(self):
        self.runner.write_text(f"from pathlib import Path\nPath({str(self.log)!r}).touch()\n")
        body = f"from pathlib import Path\nPath({str(self.local)!r}).touch()\n"
        self.repo.write(TEST, body, self.repo.wt)
        self.repo.write("test_outside.py", body, self.repo.root)
        for path, command in (
            ("../test_outside.py", self.command),
            (TEST, [*self.command, ";", "echo", "unexpected"]),
            (TEST, []),
        ):
            with self.subTest(path=path, command=command):
                self.configure(command)
                result = self.draft(path)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse(self.log.exists(), result.stdout)
                self.assertFalse(self.local.exists(), result.stdout)

    def test_replay_incomplete_runner_never_falls_back_to_local(self):
        self.config.write_text("[test]\n")
        result = self.replay()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.local.exists(), result.stdout)

    def test_draft_reports_connection_exit_7_as_unable_to_run(self):
        self.repo.write(TEST, "print('draft-814')\n", self.repo.wt)
        self.runner.write_text("import sys\nprint('Connection refused', file=sys.stderr)\nsys.exit(7)\n")
        result = self.draft()
        self.assertEqual(result.returncode, 7, result.stdout)
        self.assertIn("無法執行", result.stdout)

    def test_draft_connection_failure_is_reported_as_unable_to_run(self):
        self.repo.write(TEST, "print('draft-814')\n", self.repo.wt)
        self.runner.write_text("import sys\nprint('offline')\nsys.exit(255)\n")
        for command in (self.command, [str(self.runner.with_name("missing-runner"))]):
            with self.subTest(command=command):
                self.configure(command)
                result = self.draft()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("無法執行", result.stdout)

    def test_draft_delivers_modified_content_without_pushing_to_origin(self):
        origin, pushed = self.runner.with_name("origin.git"), self.runner.with_name("pushed")
        self.repo.git("init", "-q", "--bare", str(origin))
        self.repo.git("config", "core.hooksPath", str(origin / "hooks"), cwd=origin)
        hook = origin / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch '{pushed}'\n")
        hook.chmod(0o755)
        self.repo.git("remote", "add", "origin", str(origin))
        self.repo.write(TEST, "print('committed')\n", self.repo.wt)
        self.repo.commit("test: 既有測試（#1）", self.repo.wt)
        self.repo.git("push", "-q", "origin", "base", "topic")
        self.assertTrue(pushed.exists())
        pushed.unlink()
        self.repo.write(TEST, "print('modified-814')\n", self.repo.wt)
        self.runner.write_text("from pathlib import Path\nimport sys\n"
                               "print('received', Path(sys.argv[1]).read_text())\nsys.exit(17)\n")
        before = self.repo.state(), self.repo.git("for-each-ref", cwd=origin)
        result = self.draft()
        self.assertIn("received print('modified-814')", result.stdout)
        self.assertEqual(result.returncode, 17, result.stdout)
        self.assertFalse(pushed.exists(), result.stdout)
        self.assertEqual((self.repo.state(), self.repo.git("for-each-ref", cwd=origin)), before)

    def test_replay_rejects_unsafe_runner_before_execution(self):
        for extra in ([";", "echo"], ["a&&b"], ["a|b"], ["$(id)"], ["`id`"], ["a\nb"], None):
            with self.subTest(extra=extra):
                self.setUp()
                self.configure([] if extra is None else [*self.command, *extra])
                result = self.replay()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse(self.log.exists(), result.stdout)
                self.assertFalse(self.local.exists(), result.stdout)

    def test_draft_rejects_disguised_escapes_and_missing_command(self):
        self.runner.write_text(f"from pathlib import Path\nPath({str(self.log)!r}).touch()\n")
        body = f"from pathlib import Path\nPath({str(self.local)!r}).touch()\n"
        outside = self.runner.with_name("test_outside.py")
        outside.write_text(body)
        chained = "tests/test_calc.py;id"
        for path in (TEST, chained):
            self.repo.write(path, body, self.repo.wt)
        link = "tests/test_link.py"
        Path(self.repo.wt, link).symlink_to(outside)
        valid = self.config.read_text()
        for path, config in ((str(outside), valid), (link, valid), (chained, valid), (TEST, "[test]\n")):
            with self.subTest(path=path, config=config):
                self.config.write_text(config)
                result = self.draft(path)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse(self.log.exists(), result.stdout)
                self.assertFalse(self.local.exists(), result.stdout)

    def test_replay_connection_failure_after_a_real_failure_is_not_red(self):
        other = "tests/test_more.py"
        for path in (TEST, other):
            self.repo.write(path, "import os, unittest\nclass Test(unittest.TestCase):\n"
                            "    def test_add(self):\n        self.assertTrue(os.path.exists('fixed'))\n",
                            self.repo.wt)
        red = self.repo.commit(red_message("python3 -I -m unittest discover -s tests"), self.repo.wt)
        self.repo.green(red, rel="fixed", body="done\n")
        self.runner.write_text(
            "from pathlib import Path\nimport sys\n"
            f"with Path({str(self.log)!r}).open('a') as log:\n    print(sys.argv[1], file=log)\n"
            f"sys.exit(0 if Path('fixed').exists() else 255 if sys.argv[1] == {other!r} else 1)\n"
        )
        result = self.invoke("tools/accept.py", "--replay", "--branch", "topic",
                             "--base", "base", "--box", self.repo.box)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("無法執行", result.stdout)
        self.assertIn(other, self.log.read_text().splitlines())

    def test_bats_replay_routes_both_snapshots_to_configured_runner(self):
        path = "test/bats/unit/run_sh_spec.bats"
        self.repo.write(path, '@test "opens" { true; }\n', self.repo.wt)
        red = self.repo.commit(red_message(f"just test bats-path {path}", "not ok 1 opens"), self.repo.wt)
        self.repo.green(red, rel="fixed", body="done\n")
        just = self.runner.with_name("just")
        just.write_text(f"#!/bin/sh\ntouch '{self.local}'\n"
                        "[ -f fixed ] && exit 0\necho 'not ok 1 opens'\nexit 1\n")
        just.chmod(0o755)
        self.runner.write_text(
            "from pathlib import Path\nimport sys\n"
            "green = Path('fixed').exists()\n"
            f"with Path({str(self.log)!r}).open('a') as log:\n"
            "    print(sys.argv[1], 'green' if green else 'red', file=log)\n"
            "print('ok 1 opens' if green else 'not ok 1 opens')\nsys.exit(0 if green else 1)\n"
        )
        with mock.patch.dict(os.environ, {"PATH": f"{just.parent}{os.pathsep}{os.environ['PATH']}"}):
            result = self.invoke("tools/accept.py", "--replay", "--branch", "topic",
                                 "--base", "base", "--box", self.repo.box)
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.log.read_text().splitlines(), [f"{path} red", f"{path} green"])
