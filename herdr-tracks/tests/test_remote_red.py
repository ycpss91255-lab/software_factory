import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from test_accept_replay import DISCOVER, ReplayRepo, red_message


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
        self.configure(self.command)

    def configure(self, command):
        self.config.write_text(f"[test]\ncommand = {json.dumps(command)}\n")

    def invoke(self, script, *args):
        return subprocess.run(
            [sys.executable, "-I", APP / script, "--worktree", self.repo.wt, *args],
            env={**os.environ, "HERDR_TRACKS_CONFIG": str(self.config)},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )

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
