import os
import sys
import unittest
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import recording_herdr
import herdr_drive as hd  # noqa: E402


class ValidateTest(unittest.TestCase):
    S = {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}}}

    def test_ok(self):
        self.assertEqual(hd.validate({"a": "x"}, self.S), [])

    def test_missing_required(self):
        self.assertTrue(hd.validate({}, self.S))

    def test_wrong_type(self):
        self.assertTrue(hd.validate({"a": 1}, self.S))


class MachineTest(unittest.TestCase):
    def tearDown(self):
        hd.MACHINE = None
        hd.SSH.clear()

    def test_hbase_local(self):
        hd.MACHINE = None
        self.assertEqual(hd.hbase(), ["herdr"])

    def test_hbase_machine(self):
        hd.MACHINE = "Win"
        self.assertEqual(hd.hbase(), ["herdr", "--machine", "Win"])

    def test_herdr_forwards_machine(self):
        hd.MACHINE = "Win"
        with mock.patch.object(hd.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="{}", stderr="")
            hd.herdr("agent", "list")
        self.assertEqual(run.call_args[0][0], ["herdr", "--machine", "Win", "agent", "list"])

    def test_scp_put_command(self):
        hd.SSH.update(target="u@h", key="/k", box="b/x")
        with mock.patch.object(hd.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            hd.scp_put("/l/t.md", "t.md")
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[0], "scp")
        self.assertIn("BatchMode=yes", cmd)
        self.assertIn("/k", cmd)
        self.assertEqual(cmd[-2:], ["/l/t.md", "u@h:b/x/t.md"])

    def test_scp_put_failure_raises(self):
        hd.SSH.update(target="u@h", key=None, box="b")
        with mock.patch.object(hd.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=1, stdout="", stderr="denied")
            with self.assertRaises(RuntimeError):
                hd.scp_put("/l/t.md", "t.md")

    def test_scp_get_returns_false_when_missing(self):
        hd.SSH.update(target="u@h", key=None, box="b")
        with mock.patch.object(hd.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=1, stdout="", stderr="no such file")
            self.assertFalse(hd.scp_get("r.json", "/l/r.json"))

    def test_machine_requires_ssh_args(self):
        argv = ["x", "--name", "n", "--task-file", "/t", "--schema-file", "/s", "--use-pane", "p", "--machine", "Win"]
        with mock.patch.object(sys, "argv", argv), self.assertRaises(SystemExit) as cm:
            hd.main()
        self.assertIn("--ssh-target", str(cm.exception))


class KindTest(unittest.TestCase):
    def test_start_args_claude_keeps_current_behaviour(self):
        self.assertEqual(hd.start_args("claude", "n1"), ["--permission-mode", "auto", "-n", "n1", *hd.NO_SUGGEST_ARGS])

    def test_start_args_codex_on_request(self):
        self.assertEqual(hd.start_args("codex", "n1"), ["-s", "workspace-write", "-a", "on-request", "--no-daemon", "-c", "check_for_update_on_startup=false",
                         "-c", "notice.hide_rate_limit_model_nudge=true"])

    def test_start_args_agy_none(self):
        self.assertEqual(hd.start_args("agy", "n1"), [])

    def test_start_args_unsupported_kind(self):
        with self.assertRaises(ValueError):
            hd.start_args("gemini", "n1")

    def _ensure(self, kind):
        a = mock.Mock(name="args", use_pane="p1", gh_user="u", cwd="/w", kind=kind)
        a.name = "n1"
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=recording_herdr(calls)), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        return [c for c in calls if c[:2] == ("agent", "start")][0]

    def test_ensure_agent_uses_kind(self):
        c = self._ensure("codex")
        self.assertEqual(c[c.index("--kind") + 1], "codex")
        self.assertEqual(c[c.index("--") + 1:], ("-s", "workspace-write", "-a", "on-request", "--no-daemon", "-c", "check_for_update_on_startup=false",
                         "-c", "notice.hide_rate_limit_model_nudge=true"))

    def test_ensure_agent_default_claude(self):
        c = self._ensure("claude")
        self.assertEqual(c[c.index("--kind") + 1], "claude")
        self.assertIn("auto", c)


if __name__ == "__main__":
    unittest.main()
