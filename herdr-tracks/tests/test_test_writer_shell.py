import json
import os
import subprocess
import shlex
import sys
import types
import unittest
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import recording_herdr
import approvals  # noqa: E402
import herdr_drive as hd  # noqa: E402
import policy  # noqa: E402
from test_lead_run import make  # noqa: E402
from test_red_by_tester_chain import CHAIN, chain_drive, val  # noqa: E402

AGENT = "i7-claude-test-writer-r2"
HASH = "0123456789abcdef"
HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "edit_scope_guard.py")


class ShellHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "p_ws")
        self.box = os.path.join(self.ws, ".box")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(self.box)
        os.makedirs(os.path.join(self.wt, "tests"))
        os.makedirs(os.path.join(self.wt, "src"))
        for rel in ("src/impl.py", "tests/test_a.py"):
            open(os.path.join(self.wt, rel), "w").close()
        with open(os.path.join(self.box, f"{AGENT}.state.json"), "w") as f:
            json.dump({"hash": HASH, "phase": "submitted", "fixes": 0}, f)

    def bash(self, cmd, role="test_writer", cwd=None):
        argv = [sys.executable, "-I", HOOK, "--role", role, "--worktree", self.wt, "--box", self.box,
                "--ws", self.ws, "--agent", AGENT]
        data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd or self.wt}
        p = subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=60)
        return p.returncode, p.stderr

    def blocked(self, cmd, **kw):
        rc, err = self.bash(cmd, **kw)
        self.assertEqual(rc, 2, f"{cmd}: {err}")
        self.assertTrue(err.startswith("已擋下"), err)

    def allowed(self, cmd, **kw):
        rc, err = self.bash(cmd, **kw)
        self.assertEqual(rc, 0, f"{cmd}: {err}")

    def test_shell_writes_to_an_implementation_file_are_blocked(self):
        for cmd in ("echo x > src/impl.py", "echo x >> src/impl.py", "sed -i s/a/b/ src/impl.py",
                    "sed -e s/a/b/ -i.bak src/impl.py", "perl -pi -e s/a/b/ src/impl.py",
                    "mv tests/test_a.py src/impl.py", "rm src/impl.py", "rm -f -- src/impl.py",
                    "cp tests/test_a.py src/impl.py", "echo x | tee src/impl.py", "touch src/new.py",
                    "truncate -s 0 src/impl.py", "dd if=/dev/zero of=src/impl.py"):
            self.blocked(cmd)

    def test_leading_redirects_and_quoted_heredoc_headers_are_checked(self):
        for cmd in ("> src/impl.py", ">> src/impl.py", "exec > src/impl.py; echo x",
                    "cat <<'EOF' > src/impl.py\nx = 1\nEOF", "cat <<'EOF' | tee src/impl.py\nx = 1\nEOF"):
            self.blocked(cmd)
        self.allowed("cat <<'EOF' > tests/test_a.py\nx = 1\nEOF")

    def test_moving_an_implementation_file_into_tests_is_blocked(self):
        self.blocked("mv src/impl.py tests/test_b.py")

    def test_writes_hidden_behind_cd_wrappers_or_chains_are_blocked(self):
        for cmd in ("cd src && rm impl.py", "ls; rm src/impl.py", "bash -c 'rm src/impl.py'",
                    "env A=1 rm src/impl.py", "find . -name impl.py -delete", "ls src | xargs rm",
                    f"rm {self.wt}/src/../src/impl.py", "rm src/*.py", "rm $(ls src)"):
            self.blocked(cmd)

    def test_shell_writes_to_test_files_and_own_box_files_are_allowed(self):
        for cmd in ("rm tests/test_a.py", "mv tests/test_a.py tests/test_b.py", "cp src/impl.py tests/test_c.py",
                    "echo x > tests/test_a.py", "touch tests/test_new.py",
                    f"echo '{{}}' > {self.box}/{AGENT}.{HASH}.result.json",
                    f"python3 -I -m unittest discover -s tests > {self.box}/i7-red.log 2>&1"):
            self.allowed(cmd)

    def test_box_control_files_and_outside_paths_are_blocked(self):
        self.blocked(f"echo x > {self.box}/{AGENT}.state.json")
        self.blocked(f"rm {self.ws}/src/a.py")
        self.blocked(f"echo x > {self.tmp}/elsewhere.txt")

    def test_read_only_commands_pass(self):
        for cmd in ("ls src", "cat src/impl.py", "git diff", "grep -n x src/impl.py 2>/dev/null",
                    "python3 -I -m unittest discover -s tests 2>&1 | tail -n 20", "sed -n 1,5p src/impl.py"):
            self.allowed(cmd)

    def test_other_roles_are_not_restricted_by_the_shell_check(self):
        self.allowed("rm src/impl.py", role="builder")

    def test_missing_command_is_blocked(self):
        argv = [sys.executable, "-I", HOOK, "--role", "test_writer", "--worktree", self.wt, "--box", self.box,
                "--ws", self.ws, "--agent", AGENT]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {}, "cwd": self.wt}),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2, p.stderr)


class CommandPromptTest(unittest.TestCase):
    setUp = ShellHookTest.setUp

    def prompt(self, cmd, role="test_writer"):
        ctx = {"worktree": self.wt, "box": self.box, "ws": self.ws, "agent": AGENT, "result_hash": HASH}
        return approvals.classify_prompt(policy.load(), role, {"type": "command", "command": cmd}, ctx, self.wt)

    def test_separated_read_only_gh_commands_remain_approved(self):
        gh = "GH_TOKEN=$(gh auth token --user tw) gh issue view 7"
        for separator in (" && ", "\n"):
            with self.subTest(separator=separator):
                verdict, why, _, _ = self.prompt(f"{gh}{separator}{gh} --comments")
                self.assertEqual(verdict, "approve", why)

    def test_joined_gh_commands_without_account_say_to_split(self):
        cmd = "gh issue view 7 gh issue view 7 --comments"
        verdict, why, _, _ = self.prompt(cmd)
        self.assertEqual(verdict, "reject", why)
        self.assertIn("請拆成單一指令", why)

    def test_gh_commands_joined_by_a_space_are_rejected_with_split_instructions(self):
        gh = "GH_TOKEN=$(gh auth token --user tw) gh issue view 7"
        self.assertEqual(self.prompt(gh)[0], "approve")
        verdict, why, _, _ = self.prompt(f"{gh} --comments {gh}")
        self.assertEqual(verdict, "reject", why)
        self.assertIn("請拆成單一指令", why)

    def test_other_rejected_multiple_command_prompts_say_to_split_them(self):
        for cmd in ("ls src && rm src/impl.py", "ls src\nrm src/impl.py"):
            with self.subTest(cmd=cmd):
                verdict, why, _, _ = self.prompt(cmd)
                self.assertEqual(verdict, "reject", why)
                self.assertIn("請拆成單一指令", why)

    def test_codex_test_writer_command_prompts_writing_implementation_files_are_rejected(self):
        for cmd in ("rm src/impl.py", "mv tests/test_a.py src/impl.py", "mv src/impl.py tests/test_b.py",
                    "cp tests/test_a.py src/impl.py", "touch src/new.py"):
            verdict, why, _, rule = self.prompt(cmd)
            self.assertEqual((verdict, rule), ("reject", "test_writer_scope"), f"{cmd}: {why}")

    def test_codex_test_writer_command_prompts_on_test_files_are_approved(self):
        for cmd in ("rm tests/test_a.py", "mv tests/test_a.py tests/test_b.py", "cp src/impl.py tests/test_c.py"):
            self.assertEqual(self.prompt(cmd)[0], "approve", cmd)

    def test_builder_command_prompts_are_unchanged(self):
        self.assertEqual(self.prompt("rm src/impl.py", role="builder")[0], "approve")


def pre_tool_use(argv):
    argv = list(argv)
    [raw] = [argv[i + 1] for i, x in enumerate(argv[:-1]) if x == "--settings"]
    return json.loads(raw)["hooks"]["PreToolUse"]


class ShellGuardStartTest(unittest.TestCase):
    CMD = "python3 -I /s/herdr-tracks/hooks/edit_scope_guard.py --role test_writer --worktree /w"

    def test_claude_gets_a_bash_entry_when_a_shell_guard_is_given(self):
        entries = pre_tool_use(hd.start_args("claude", "n", edit_guard=self.CMD, shell_guard=self.CMD))
        bash = [e for e in entries if e["matcher"] == "Bash"]
        self.assertEqual(bash, [{"matcher": "Bash", "hooks": [{"type": "command", "command": self.CMD}]}])
        self.assertTrue(any("Write" in e["matcher"].split("|") for e in entries))

    def test_ensure_agent_passes_the_shell_guard_to_claude(self):
        a = types.SimpleNamespace(name=AGENT, kind="claude", use_pane="p1", tab=None, split_in=None, gh_user="u",
                                  cwd="/w", workspace="w1", model=None, effort=None, edit_guard=self.CMD,
                                  shell_guard=self.CMD)
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=recording_herdr(calls)), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        start = [c for c in calls if c[:2] == ("agent", "start")][0]
        entries = pre_tool_use(start[start.index("--") + 1:])
        self.assertIn("Bash", [e["matcher"] for e in entries])

    def test_lead_starts_the_claude_test_writer_with_the_shell_guard(self):
        r, d, _ = make(_paths.tmpdir(), drive=chain_drive(), resolved=CHAIN)
        r.verify(7)
        calls = {val(c, "--name"): c for c in d.calls}
        claude = calls["i7-claude-test-writer-r2"]
        guard = val(claude, "--shell-guard")
        self.assertTrue(guard)
        self.assertEqual(guard, val(claude, "--edit-guard"))
        self.assertEqual(val(shlex.split(guard), "--role"), "test_writer")
        self.assertIsNone(val(calls["i7-codex-test-writer"], "--shell-guard"))
        self.assertIsNone(val(calls["i7-codex-builder"], "--shell-guard"))


class RemoteGuardStartTest(unittest.TestCase):
    CMD = ShellGuardStartTest.CMD
    REMOTE = f"C:/U/herdr_box/{AGENT}.settings.json"

    def agent(self, box):
        return types.SimpleNamespace(name=AGENT, kind="claude", use_pane="p1", tab=None, split_in=None, gh_user="u",
                                     cwd="C:/w", workspace="w1", model=None, effort=None, edit_guard=self.CMD,
                                     shell_guard=self.CMD, box=box, remote_home="C:/U", remote_box="herdr_box")

    @staticmethod
    def remote_hook(cmd, stdin=None, timeout=None):
        blocked = stdin is not None and json.loads(stdin).get("tool_name") == "Write"
        return subprocess.CompletedProcess(["ssh", cmd], 2 if blocked else 0, "", "")

    def ensure(self, a, scp):
        calls = []
        with mock.patch.object(hd, "MACHINE", "Win"), \
                mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=recording_herdr(calls)), \
                mock.patch.object(hd, "scp_put", side_effect=scp), \
                mock.patch.object(hd, "ssh_run", side_effect=self.remote_hook), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        return calls

    def test_remote_claude_refuses_to_start_a_guard_without_a_settings_file(self):
        with mock.patch.object(hd, "MACHINE", "Win"):
            with self.assertRaises(ValueError):
                hd.start_args("claude", "n", edit_guard=self.CMD, shell_guard=self.CMD)

    def test_remote_claude_reads_the_hooks_from_a_settings_file(self):
        with mock.patch.object(hd, "MACHINE", "Win"):
            argv = hd.start_args("claude", "n", edit_guard=self.CMD, shell_guard=self.CMD, settings_file=self.REMOTE)
        self.assertEqual(argv[argv.index("--settings") + 1], self.REMOTE)

    def test_remote_ensure_agent_uploads_the_hook_settings_and_points_claude_at_them(self):
        box = _paths.tmpdir()
        sent = {}
        calls = self.ensure(self.agent(box), lambda local, name: sent.update({name: json.load(open(local))}))
        st = sent[f"{AGENT}.settings.json"]
        self.assertEqual(sorted(e["matcher"] for e in st["hooks"]["PreToolUse"]),
                         sorted(["Bash", hd.EDIT_TOOLS_MATCHER]))
        start = [c for c in calls if c[:2] == ("agent", "start")][0]
        self.assertEqual(start[start.index("--settings") + 1], self.REMOTE)

    def test_remote_upload_failure_does_not_start_the_agent(self):
        def fail(local, name):
            raise RuntimeError("scp 上傳失敗")
        calls = []
        with self.assertRaises(RuntimeError):
            calls = self.ensure(self.agent(_paths.tmpdir()), fail)
        self.assertFalse([c for c in calls if c[:2] == ("agent", "start")])


if __name__ == "__main__":
    unittest.main()
