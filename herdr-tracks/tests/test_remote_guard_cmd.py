import os
import shlex
import sys
import types
import unittest
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import recording_herdr
import herdr_drive as hd  # noqa: E402
import lead_run  # noqa: E402
from test_lead_run import make  # noqa: E402
from test_red_by_tester_chain import CHAIN, chain_drive, val  # noqa: E402
from test_remote_hook_selfcheck import FakeRemote  # noqa: E402

AGENT = "i7-claude-test-writer-r2"
SKILL = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
WIN_HOME = "D:/remote"


class WindowsRemote(FakeRemote):
    def __init__(self, root, path):
        super().__init__(path=path)
        self.root = root

    def __call__(self, argv, **kw):
        if argv[0] == "ssh" and kw.get("input") is not None:
            argv = [*argv[:-1], argv[-1].replace(WIN_HOME, self.root)]
        return super().__call__(argv, **kw)


class RemoteGuardCmdTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.remote = os.path.join(self.tmp, "remote_home")
        os.makedirs(os.path.join(self.remote, "src"))
        os.symlink(SKILL, os.path.join(self.remote, "src", "herdr-tracks"))

    def guards(self, machine, tmp=None, **kw):
        r, d, _ = make(tmp or self.tmp, drive=chain_drive(), resolved=CHAIN, **kw)
        r.remote_roles = {"test_writer": machine}
        local_hook = os.path.join(r.ws, "src", "herdr-tracks", "hooks", "edit_scope_guard.py")
        with mock.patch.object(lead_run, "GUARD_HOOK", local_hook, create=True):
            r.verify(7)
        calls = {val(c, "--name"): c for c in d.calls}
        return r, val(calls[AGENT], "--edit-guard"), val(calls[AGENT], "--shell-guard")

    def assert_no_local_path(self, r, cmd):
        for local in (r.ws, r.box, r.wt_path, SKILL, lead_run.HERE):
            self.assertNotIn(local, cmd, f"遠端角色的 guard 指令仍含本機路徑 {local}")

    def start(self, edit_guard, shell_guard, remote):
        a = types.SimpleNamespace(name=AGENT, kind="claude", use_pane="p1", tab=None, split_in=None, gh_user="u",
                                  cwd="C:/w", workspace="w1", model=None, effort=None, edit_guard=edit_guard,
                                  shell_guard=shell_guard, box=os.path.join(self.tmp, "box"), remote_home=WIN_HOME,
                                  remote_box="herdr_box")
        os.makedirs(a.box, exist_ok=True)
        calls = []
        with mock.patch.object(hd, "MACHINE", "Win"), \
                mock.patch.dict(hd.SSH, {"target": "u@h", "key": None, "box": "herdr_box"}), \
                mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=recording_herdr(calls)), \
                mock.patch.object(hd, "scp_put"), \
                mock.patch.object(hd.subprocess, "run", side_effect=remote), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        return [c for c in calls if c[:2] == ("agent", "start")]

    def test_posix_remote_role_gets_remote_skill_path_and_python3_accepted_by_the_selfcheck(self):
        r, edit, shell = self.guards({"label": "Box", "ssh_target": "u@h", "remote_home": self.remote})
        self.assertEqual(edit, shell)
        self.assert_no_local_path(r, edit)
        argv = shlex.split(edit)
        self.assertEqual(argv[:3], ["python3", "-I", f"{self.remote}/src/herdr-tracks/hooks/edit_scope_guard.py"])
        self.assertEqual(val(argv, "--worktree"), f"{self.remote}/worktree/7/demo")
        self.assertEqual(val(argv, "--ws"), self.remote)
        self.assertEqual(val(argv, "--box"), f"{self.remote}/herdr_box")
        self.assertEqual(val(argv, "--agent"), AGENT)
        remote = FakeRemote()
        self.assertTrue(self.start(edit, shell, remote))
        self.assertEqual({c for c, _ in remote.probes}, {edit})

    def test_windows_remote_role_gets_forward_slash_paths_and_python_accepted_by_the_selfcheck(self):
        r, edit, shell = self.guards({"label": "Win", "ssh_target": "u@h", "remote_home": "D:\\remote\\"})
        self.assert_no_local_path(r, edit)
        self.assertNotIn("'", edit)
        self.assertNotIn("\\", edit)
        argv = edit.split()
        self.assertEqual(argv[:3], ["python", "-I", f"{WIN_HOME}/src/herdr-tracks/hooks/edit_scope_guard.py"])
        self.assertEqual(val(argv, "--worktree"), f"{WIN_HOME}/worktree/7/demo")
        self.assertEqual(val(argv, "--ws"), WIN_HOME)
        self.assertEqual(val(argv, "--box"), f"{WIN_HOME}/herdr_box")
        shim = os.path.join(self.tmp, "win-bin")
        os.makedirs(shim)
        os.symlink(sys.executable, os.path.join(shim, "python"))
        remote = WindowsRemote(self.remote, shim)
        self.assertTrue(self.start(edit, shell, remote))
        self.assertTrue(remote.probes)

    def test_policy_inside_ws_is_mapped_and_outside_ws_is_refused(self):
        ws = os.path.join(self.tmp, "p_ws")
        r, edit, _ = self.guards({"remote_home": self.remote}, policy_file=os.path.join(ws, "policy.toml"))
        self.assertEqual(val(shlex.split(edit), "--policy"), f"{self.remote}/policy.toml")
        with self.assertRaisesRegex(ValueError, "#612"):
            self.guards({"remote_home": self.remote}, tmp=os.path.realpath(_paths.tmpdir()),
                        policy_file=os.path.join(self.tmp, "elsewhere", "policy.toml"))

    def test_local_role_keeps_the_local_command_even_with_a_machine_config(self):
        r, d, _ = make(self.tmp, drive=chain_drive(), resolved=CHAIN)
        r.remote_roles = {"builder": {"remote_home": self.remote}}
        r.verify(7)
        calls = {val(c, "--name"): c for c in d.calls}
        argv = shlex.split(val(calls[AGENT], "--edit-guard"))
        self.assertEqual(argv[0], "python3")
        self.assertEqual(os.path.realpath(argv[2]), os.path.join(SKILL, "hooks", "edit_scope_guard.py"))
        self.assertEqual(val(argv, "--ws"), r.ws)


if __name__ == "__main__":
    unittest.main()
