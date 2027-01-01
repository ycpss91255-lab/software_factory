import json
import os
import shlex
import subprocess
import types
import unittest
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import recording_herdr
import herdr_drive as hd  # noqa: E402

AGENT = "i7-claude-test-writer-r2"
HOOK = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "edit_scope_guard.py"))
REAL_RUN = subprocess.run


class FakeRemote:
    def __init__(self, path=None, timeout=False):
        self.path, self.timeout, self.probes = path, timeout, []

    def __call__(self, argv, **kw):
        if argv[0] == "ssh" and kw.get("input") is not None:
            self.probes.append((argv[-1], kw["input"]))
            if self.timeout:
                raise subprocess.TimeoutExpired(argv, kw.get("timeout") or 1)
            env = dict(os.environ)
            if self.path is not None:
                env["PATH"] = self.path
            return REAL_RUN(["/bin/sh", "-c", argv[-1]], input=kw["input"], capture_output=True, text=True, env=env)
        return subprocess.CompletedProcess(argv, 0, "", "")


class RemoteHookSelfCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "p_ws")
        self.box = os.path.join(self.ws, ".box")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(self.box)
        os.makedirs(self.wt)

    def guard(self, hook=HOOK):
        return " ".join(shlex.quote(x) for x in ("python3", "-I", hook, "--role", "test_writer", "--worktree", self.wt,
                                                  "--box", self.box, "--ws", self.ws, "--agent", AGENT))

    def agent(self, edit_guard, shell_guard=None):
        return types.SimpleNamespace(name=AGENT, kind="claude", use_pane="p1", tab=None, split_in=None, gh_user="u",
                                     cwd="C:/w", workspace="w1", model=None, effort=None, edit_guard=edit_guard,
                                     shell_guard=shell_guard, box=self.box, remote_home="C:/U", remote_box="herdr_box")

    def ensure(self, a, remote):
        calls = []
        with mock.patch.object(hd, "MACHINE", "Win"), \
                mock.patch.dict(hd.SSH, {"target": "u@h", "key": None, "box": "herdr_box"}), \
                mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=recording_herdr(calls)), \
                mock.patch.object(hd, "scp_put"), \
                mock.patch.object(hd.subprocess, "run", side_effect=remote), \
                mock.patch.object(hd.time, "sleep"):
            try:
                hd.ensure_agent(a)
                err = None
            except RuntimeError as e:
                err = e
        started = [c for c in calls if c[:2] == ("agent", "start")]
        return started, err

    def assert_refused(self, started, err, *words):
        self.assertFalse(started, "hook 自我檢查不通過時 agent 不應啟動")
        self.assertIsNotNone(err, "hook 自我檢查不通過時應回報錯誤")
        for w in words:
            self.assertIn(w, str(err))

    def test_working_remote_hook_is_probed_with_the_exact_command_before_the_agent_starts(self):
        g = self.guard()
        remote = FakeRemote()
        started, err = self.ensure(self.agent(g, g), remote)
        self.assertIsNone(err)
        self.assertTrue(started)
        self.assertTrue(remote.probes, "啟動前應以 ssh 在遠端執行 hook 指令")
        self.assertEqual({cmd for cmd, _ in remote.probes}, {g})
        events = [json.loads(stdin) for _, stdin in remote.probes]
        self.assertTrue(all(isinstance(e, dict) and "tool_name" in e for e in events))

    def test_remote_without_python3_does_not_start(self):
        empty = os.path.join(self.tmp, "empty-bin")
        os.makedirs(empty)
        started, err = self.ensure(self.agent(self.guard()), FakeRemote(path=empty))
        self.assert_refused(started, err, "#437")

    def test_wrong_remote_hook_path_does_not_start(self):
        g = self.guard(os.path.join(self.tmp, "missing", "edit_scope_guard.py"))
        started, err = self.ensure(self.agent(g), FakeRemote())
        self.assert_refused(started, err, "#437")

    def test_remote_hook_that_returns_zero_does_not_start(self):
        g = "python3 -I -c " + shlex.quote("import sys; sys.stdin.read()")
        started, err = self.ensure(self.agent(g), FakeRemote())
        self.assert_refused(started, err, "#437")

    def test_broken_shell_guard_alone_still_blocks_the_start(self):
        bad = self.guard(os.path.join(self.tmp, "missing", "edit_scope_guard.py"))
        started, err = self.ensure(self.agent(self.guard(), bad), FakeRemote())
        self.assert_refused(started, err, "#437")

    def test_remote_probe_timeout_does_not_start(self):
        started, err = self.ensure(self.agent(self.guard()), FakeRemote(timeout=True))
        self.assert_refused(started, err, "#437")


if __name__ == "__main__":
    unittest.main()
