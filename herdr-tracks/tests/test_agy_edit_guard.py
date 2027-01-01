import json
import os
import shlex
import subprocess
import sys
import types
import unittest
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import recording_herdr
import herdr_drive as hd  # noqa: E402
import ws_harness  # noqa: E402
from test_lead_run import make  # noqa: E402
from test_red_by_tester_chain import CHAIN, chain_drive, val  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "..", "hooks", "edit_scope_guard.py")
AGENT = "i7-agy-test-writer"
HASH = "0123456789abcdef"
GUARD_ENV = "HERDR_TRACKS_EDIT_GUARD"
WS = "/w/demo_ws"


def agy_edit_argv(tool):
    entry = ws_harness.agy_hooks(WS)[ws_harness.AGY_HOOK_NAME]["PreToolUse"]
    hooks = [h for g in entry if g["matcher"] == tool for h in g["hooks"] if "edit_scope_guard.py" in h["command"]]
    if not hooks:
        raise AssertionError(f"<ws>/.agents/hooks.json 沒有 {tool} 的 hook")
    argv = shlex.split(hooks[0]["command"])
    script = [i for i, a in enumerate(argv) if a.endswith("edit_scope_guard.py")][0]
    return [sys.executable] + argv[1:script] + [HOOK] + argv[script + 1:]


class AgyHooksFileTest(unittest.TestCase):
    def test_write_and_edit_tools_are_guarded_by_the_edit_scope_guard(self):
        entry = ws_harness.agy_hooks(WS)[ws_harness.AGY_HOOK_NAME]["PreToolUse"]
        for tool in ("write_file", "edit_file"):
            with self.subTest(tool=tool):
                cmds = [h["command"] for g in entry if g["matcher"] == tool for h in g["hooks"]
                        if "edit_scope_guard.py" in h["command"]]
                self.assertEqual(len(cmds), 1, entry)
                argv = shlex.split(cmds[0])
                self.assertEqual(argv[:2], ["python3", "-I"])
                self.assertEqual(argv[2], os.path.join(WS, ".herdr-tracks", "app", "hooks", "edit_scope_guard.py"))
                self.assertEqual(argv[3:], ["--agy"])


class AgyEditGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "p_ws")
        self.box = os.path.join(self.ws, ".box")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        self.outside = os.path.join(self.tmp, "outside")
        for d in (self.box, os.path.join(self.wt, "tests"), self.outside):
            os.makedirs(d)
        with open(os.path.join(self.box, f"{AGENT}.state.json"), "w") as f:
            json.dump({"hash": HASH, "phase": "submitted", "fixes": 0}, f)

    def guard_cmd(self, role="test_writer", extra=()):
        parts = ["python3", "-I", "/app/hooks/edit_scope_guard.py", "--role", role, "--worktree", self.wt,
                 "--box", self.box, "--ws", self.ws, "--agent", AGENT, *extra]
        return " ".join(shlex.quote(x) for x in parts)

    def run_hook(self, data, tool="write_file", agent=True, guard=True, role="test_writer", extra=()):
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_TRACKS_AGENT", GUARD_ENV)}
        if agent:
            env["HERDR_TRACKS_AGENT"] = "1"
        if guard is True:
            env[GUARD_ENV] = self.guard_cmd(role, extra)
        elif guard:
            env[GUARD_ENV] = guard
        text = data if isinstance(data, str) else json.dumps(data)
        p = subprocess.run(agy_edit_argv(tool), input=text, capture_output=True, text=True, env=env, timeout=60)
        return p.returncode, p.stdout

    def payload(self, path, tool="write_file"):
        args = {"Path": path, "Content": "x"} if tool == "write_file" else {"Path": path, "Target": "a", "Replacement": "b"}
        return {"conversationId": "c1", "hookEventName": "PreToolUse", "cwd": self.wt,
                "toolCall": {"id": "call_1", "name": tool, "args": args}}

    def write(self, path, tool="write_file", **kw):
        return self.run_hook(self.payload(path, tool), tool=tool, **kw)

    def assert_denied(self, res, needle=None):
        rc, out = res
        self.assertEqual(rc, 0)
        self.assertTrue(out.strip(), "hook 沒有在 stdout 輸出 agy 會採用的 decision")
        d = json.loads(out)
        self.assertEqual(set(d), {"decision", "reason"})
        self.assertEqual(d["decision"], "deny")
        if needle:
            self.assertIn(needle, d["reason"])

    def assert_passed(self, res):
        self.assertEqual((res[0], res[1].strip()), (0, ""))

    def test_writing_outside_the_worktree_and_box_is_denied(self):
        for tool in ("write_file", "edit_file"):
            with self.subTest(tool=tool):
                self.assert_denied(self.write(os.path.join(self.outside, "a.py"), tool))

    def test_test_writer_writing_an_implementation_file_is_denied(self):
        for tool in ("write_file", "edit_file"):
            with self.subTest(tool=tool):
                self.assert_denied(self.write(os.path.join(self.wt, "src", "a.py"), tool), "測試檔")

    def test_writes_inside_the_scope_are_left_to_agy(self):
        self.assert_passed(self.write(os.path.join(self.wt, "tests", "test_a.py")))
        self.assert_passed(self.write(os.path.join(self.wt, "tests", "test_a.py"), "edit_file"))
        self.assert_passed(self.write(os.path.join(self.box, f"{AGENT}.{HASH}.result.json")))
        self.assert_passed(self.write("tests/test_b.py"))

    def test_dot_dot_escaping_the_worktree_is_denied(self):
        self.assert_denied(self.write(os.path.join(self.wt, "tests", "..", "..", "..", "..", "..", "outside", "test_a.py")))

    def test_symlink_leading_outside_is_denied(self):
        os.symlink(self.outside, os.path.join(self.wt, "tests", "link"))
        self.assert_denied(self.write(os.path.join(self.wt, "tests", "link", "test_a.py")))

    def test_unknown_tool_name_is_denied(self):
        for tool in ("view_file", "write_to_file", "", None):
            with self.subTest(tool=tool):
                data = self.payload(os.path.join(self.wt, "tests", "test_a.py"))
                data["toolCall"]["name"] = tool
                self.assert_denied(self.run_hook(data))

    def test_broken_input_is_denied(self):
        good = os.path.join(self.wt, "tests", "test_a.py")
        for data in ("{not json", "[]", {"toolCall": []}, {"toolCall": {"name": "write_file", "args": []}},
                     {"toolCall": {"name": "write_file", "args": {"Content": "x"}}},
                     {"toolCall": {"name": "write_file", "args": {"Path": 5}}},
                     dict(self.payload(good), cwd=7)):
            with self.subTest(data=data):
                self.assert_denied(self.run_hook(data))

    def test_hook_errors_are_denied(self):
        missing = ("--policy", os.path.join(self.tmp, "missing.toml"))
        self.assert_denied(self.write(os.path.join(self.wt, "tests", "test_a.py"), extra=missing))

    def test_malformed_guard_context_is_denied(self):
        for bad in ("python3 -I /app/hooks/edit_scope_guard.py --role", "python3 -I /x/other.py --role tester",
                    "'unbalanced"):
            with self.subTest(bad=bad):
                self.assert_denied(self.write(os.path.join(self.wt, "tests", "test_a.py"), guard=bad))

    def test_unknown_role_is_denied(self):
        self.assert_denied(self.write(os.path.join(self.wt, "tests", "test_a.py"), role="wizard"))

    def test_readonly_role_cannot_write_into_the_worktree(self):
        self.assert_denied(self.write(os.path.join(self.wt, "tests", "test_a.py"), role="tester"))

    def test_outside_an_agent_pane_nothing_is_decided(self):
        self.assert_passed(self.write(os.path.join(self.outside, "a.py"), agent=False))

    def test_agent_without_a_guard_context_is_left_to_agy(self):
        self.assert_passed(self.write(os.path.join(self.outside, "a.py"), guard=None))
        self.assert_passed(self.write(os.path.join(self.outside, "a.py"), guard=""))


class PaneEnvTest(unittest.TestCase):
    CMD = "python3 -I /s/herdr-tracks/hooks/edit_scope_guard.py --role test_writer --worktree '/w/a b'"

    def env_of(self, cmd):
        p = subprocess.run(["sh", "-c", cmd.split("; cd ")[0] + f"; printf %s \"${GUARD_ENV}\""],
                           capture_output=True, text=True, timeout=30)
        return p.stdout

    def test_agy_guard_is_exported_into_the_pane(self):
        self.assertEqual(self.env_of(hd.pane_init_cmd("u", "/w", edit_guard=self.CMD)), self.CMD)

    def test_a_reused_pane_is_cleared_when_there_is_no_guard(self):
        self.assertIn(f"{GUARD_ENV}=", hd.pane_init_cmd("u", "/w"))
        p = subprocess.run(["sh", "-c", f"export {GUARD_ENV}=stale; " + hd.pane_init_cmd("u", "/w").split("; cd ")[0]
                            + f"; printf %s \"${GUARD_ENV}\""], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.stdout, "")

    def ensure(self, kind):
        a = types.SimpleNamespace(name=AGENT, kind=kind, use_pane="p1", tab=None, split_in=None, gh_user="u",
                                  cwd="/w", workspace="w1", model=None, effort=None, edit_guard=self.CMD)
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=recording_herdr(calls)), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        return " ".join(" ".join(map(str, c)) for c in calls if c[:2] == ("pane", "run"))

    def test_ensure_agent_exports_the_guard_for_agy_only(self):
        self.assertIn(f"{GUARD_ENV}={shlex.quote(self.CMD)}", self.ensure("agy"))
        self.assertNotIn(shlex.quote(self.CMD), self.ensure("claude"))


class LeadWiringTest(unittest.TestCase):
    def guard_of(self, resolved, name):
        r, d, _ = make(_paths.tmpdir(), drive=chain_drive(), resolved=resolved)
        r.verify(7)
        call = next(c for c in d.calls if val(c, "--name") == name)
        guard = val(call, "--edit-guard")
        self.assertTrue(guard, call)
        argv = shlex.split(guard)
        self.assertEqual(os.path.realpath(argv[2]), os.path.realpath(HOOK))
        return r, argv

    def test_agy_test_writer_is_started_with_the_edit_guard(self):
        res = json.loads(json.dumps(CHAIN))
        res["chain"]["test_writers"] = ["codex", "agy"]
        r, argv = self.guard_of(res, "i7-agy-test-writer-r2")
        self.assertEqual(val(argv, "--role"), "test_writer")
        self.assertEqual(val(argv, "--worktree"), r.wt_path)

    def test_agy_acceptance_tester_is_started_with_the_edit_guard(self):
        res = json.loads(json.dumps(CHAIN))
        res["chain"]["acceptance"] = "agy"
        _, argv = self.guard_of(res, "i7-agy-tester")
        self.assertEqual(val(argv, "--role"), "tester")


if __name__ == "__main__":
    unittest.main()
