import io
import json
import os
from pathlib import Path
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
INVALID_FAILURES = (
    "ERROR: test_calc.py: Connection refused",
    "ERROR: test_calc: Connection refused",
    "FAIL: test_calc",
    "FAIL: test_calc (bad-id)",
    "ERROR: test_calc (tests.Test.test_calc): Connection refused",
    "FAILED tests/test_calc.txt::test_add",
    "ERROR tests/test_calc.py::test_add: Connection refused",
    "FAILED tests/test_calc.py::test_add[1]invalid",
)
VALID_FAILURES = (
    "ERROR: test_add (test_calc.Test.test_add) (x=1)",
    "FAILED tests/test_calc.py::test_add",
    "ERROR tests/test_calc.py::test_add[1-2] - setup failed",
    "FAILED tests/test_calc.py::Test::test_add[1-2]",
)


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
        argv = ["herdr_drive.py", "--name", name, "--kind", "codex", "--split-in", "anchor",
                "--gh-user", "acct", "--repo", "org/project", "--cwd", str(root), "--ws", str(root),
                "--worktree", self.repo.wt, "--box", str(root / ".box"),
                "--task-file", str(root / "task.md"), "--schema-file", str(root / "schema.json"),
                "--config", str(self.config), "--poll-s", "0"]
        return self.pane_env(argv, name, "codex")

    def pane_env(self, argv, name, kind):
        root = self.config.parent
        gh = root / "gh"
        gh.write_text("#!/bin/sh\nexit 0\n")
        gh.chmod(0o755)
        herdr = root / "herdr"
        herdr.write_text(f"""#!{sys.executable}
import json, os, subprocess, sys
from pathlib import Path

root = Path(__file__).parent
started = root / "started"
agent = dict(name={name!r}, pane_id="p1", agent_status="working", kind={kind!r})
cmd = sys.argv[1:3]
result = dict()
if cmd == ["agent", "get"]:
    if not started.exists():
        sys.exit(1)
    result = dict(agent=agent)
elif cmd == ["agent", "list"]:
    result = dict(agents=[agent] if started.exists() else [])
elif cmd == ["pane", "layout"]:
    result = dict(layout=dict(panes=[dict(pane_id="anchor", rect=dict(width=80, height=30))]))
elif cmd == ["pane", "process-info"]:
    result = dict(process_info=dict(shell_pid=42, foreground_processes=[dict(pid=42, name="sh")]))
elif cmd == ["pane", "split"]:
    result = dict(pane=dict(pane_id="p1"))
elif cmd == ["pane", "run"] and not (root / "inherited").exists():
    subprocess.run(["/bin/sh", "-c", sys.argv[4] + '; "$1" -I "$2"', "pane",
                    sys.executable, root / "probe.py"], cwd=root, stdout=subprocess.DEVNULL,
                   env=dict(PATH=str(root), HOME=str(root)), check=True)
elif cmd == ["agent", "start"]:
    started.touch()
print(json.dumps(dict(result=result)))
""")
        herdr.chmod(0o755)
        (root / "probe.py").write_text(
            "import json, os\nfrom pathlib import Path\n"
            "Path(__file__).with_name('inherited').write_text(json.dumps(dict(os.environ)))\n"
        )
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.dict(os.environ, {"PATH": f"{root}{os.pathsep}{os.environ['PATH']}"}), \
                redirect_stdout(out), redirect_stderr(out), self.assertRaises(SystemExit):
            drive.main()
        self.assertTrue((root / "started").exists(), out.getvalue())
        inherited = json.loads((root / "inherited").read_text())
        self.assertEqual(inherited.get("HERDR_TRACKS_CONFIG"), str(self.config))
        return {**{k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")},
                **{k: v for k, v in inherited.items() if k.startswith("HERDR_TRACKS_")}}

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
        return self.pane_env(["herdr_drive.py", *argv], val(argv, "--name"), kind)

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
                                       "print('received', Path(sys.argv[1]).read_text())\nprint('FAIL: test_add (test_calc.Test.test_add)')\nsys.exit(17)\n")
                result = self.draft()
                self.assertIn("received print('draft-814')", result.stdout)
                self.assertEqual(result.returncode, 17, result.stdout)

    def replay(self, red_code=1, message=None):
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
            f"message = {message!r}\n"
            "if red and message is not None: print(message, file=sys.stderr)\n"
            f"if red and {red_code} == 1: print('FAIL: test_add (test_calc.Test.test_add)')\n"
            f"if red and {red_code} == 6: print('Could not resolve host', file=sys.stderr)\n"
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

    def test_replay_dns_failure_is_not_red(self):
        self.check_unavailable_replay(6)

    def test_replay_unnamed_failure_is_not_red(self):
        self.check_unavailable_replay(43)

    def test_replay_requires_complete_failure_line(self):
        for message in INVALID_FAILURES:
            with self.subTest(message=message):
                self.setUp()
                self.check_unavailable_replay(43, message)

    def test_draft_requires_complete_failure_line(self):
        for message in INVALID_FAILURES:
            with self.subTest(message=message):
                self.check_unavailable_draft(43, message)

    def test_replay_accepts_complete_failure_lines(self):
        for message in VALID_FAILURES:
            with self.subTest(message=message):
                self.setUp()
                result = self.replay(43, message)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("無法執行", result.stdout)
                self.assertEqual(self.log.read_text().splitlines(), [f"{TEST} red", f"{TEST} green"])

    def check_unavailable_replay(self, code, message=None):
        result = self.replay(red_code=code, message=message)
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertIn(f"{TEST} red", self.log.read_text().splitlines())
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("無法執行", result.stdout)

    def test_draft_dns_failure_is_unavailable(self):
        self.check_unavailable_draft(6, "Could not resolve host")

    def test_draft_unnamed_failure_is_unavailable(self):
        self.check_unavailable_draft(43, "")

    def check_unavailable_draft(self, code, message):
        self.repo.write(TEST, "print('draft-814')\n", self.repo.wt)
        self.runner.write_text(f"import sys\nprint({message!r}, file=sys.stderr)\nsys.exit({code})\n")
        result = self.draft()
        self.assertEqual(result.returncode, code, result.stdout)
        self.assertIn("無法執行", result.stdout)

    def test_draft_named_failure_is_a_test_failure_for_any_exit_code(self):
        for path, failure in (
            (TEST, "FAIL: test_add (test_calc.Test.test_add)"),
            *((TEST, message) for message in VALID_FAILURES),
            (TEST, "FAILED tests/test_calc.py::Test::test_add - assert 0 == 3"),
            ("test/bats/unit/run_sh_spec.bats", "not ok 1 opens"),
        ):
            for code in (7, 255):
                with self.subTest(failure=failure, code=code):
                    self.repo.write(path, "draft-814\n", self.repo.wt)
                    self.runner.write_text(f"import sys\nprint({failure!r})\nsys.exit({code})\n")
                    result = self.draft(path)
                    self.assertIn(failure, result.stdout)
                    self.assertEqual(result.returncode, code, result.stdout)
                    self.assertNotIn("無法執行", result.stdout)

    def test_replay_named_failure_is_red_for_any_exit_code(self):
        for code in (7, 255):
            with self.subTest(code=code):
                self.setUp()
                self.repo.write(TEST, "import unittest, calc\nclass Test(unittest.TestCase):\n"
                                "    def test_add(self):\n        self.assertEqual(calc.add(1, 2), 3)\n",
                                self.repo.wt)
                self.repo.green(self.repo.commit(red_message(DISCOVER), self.repo.wt))
                self.runner.write_text(
                    "from pathlib import Path\nimport sys\n"
                    "red = 'return 0' in Path('calc.py').read_text()\n"
                    f"with Path({str(self.log)!r}).open('a') as log:\n"
                    "    print(sys.argv[1], 'red' if red else 'green', file=log)\n"
                    "if red: print('FAIL: test_add (test_calc.Test.test_add)')\n"
                    f"sys.exit({code} if red else 0)\n"
                )
                result = self.invoke("tools/accept.py", "--replay", "--branch", "topic",
                                     "--base", "base", "--box", self.repo.box)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("無法執行", result.stdout)
                self.assertEqual(self.log.read_text().splitlines(), [f"{TEST} red", f"{TEST} green"])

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
            "print('FAIL: test_add (test_calc.Test.test_add)')\nsys.exit(17)\n"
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
                               "print('received', Path(sys.argv[1]).read_text())\nprint('FAIL: test_add (test_calc.Test.test_add)')\nsys.exit(17)\n")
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
            f"if not Path('fixed').exists() and sys.argv[1] != {other!r}:\n"
            "    print('FAIL: test_add (test_calc.Test.test_add)')\n"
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
        self.env["PATH"] = f"{just.parent}{os.pathsep}{self.env['PATH']}"
        subprocess.run(["just", "test", "bats-path", path], env=self.env,
                       cwd=self.repo.wt, capture_output=True, check=True)
        self.assertTrue(self.local.exists())
        self.local.unlink()
        result = self.invoke("tools/accept.py", "--replay", "--branch", "topic",
                             "--base", "base", "--box", self.repo.box)
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.log.read_text().splitlines(), [f"{path} red", f"{path} green"])
