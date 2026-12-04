"""init_launch（#292，A 流程）：唯讀算出完整的 init 指令，印成單行，或放進 herdr `init` tab 新 pane 的輸入列但不按 Enter。
強制方式（程式）：指令不含 --apply／--yes 與換行；送出的 herdr 呼叫只有 send-text（沒有 pane run、send-keys），內容不含換行或控制字元；
不搶焦點；同意仍只來自使用者在終端機按 Enter。以 fake herdr 測試，不碰任何真實 tab。"""
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import init_launch  # noqa: E402
import policy  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.abspath(os.path.join(HERE, "..", "init", "init_launch.py"))
CLONE = os.path.abspath(os.path.join(HERE, "..", ".."))
INIT_PY = os.path.join(CLONE, "herdr-tracks", "init", "init.py")
FORBIDDEN_FLAGS = ("--apply", "--yes")


def calls_with(h, *prefix):
    return [c for c in h.calls if c[:len(prefix)] == list(prefix)]


def run_main(argv, h=None, env=None):
    out, err = io.StringIO(), io.StringIO()
    # 訊息語系取自 --config 的 [init] lang（#298）；這裡的 /w/c.toml 不存在，斷言是英文，所以固定以 en 執行
    with mock.patch.object(init_launch, "current_lang", lambda config=None, env=None: "en"):
        rc = init_launch.main(argv, run=h, env=env if env is not None else {"HERDR_WORKSPACE_ID": "w1"}, out=out, err=err)
    return rc, out.getvalue(), err.getvalue()


class BuildCommandTest(unittest.TestCase):
    def test_command_is_the_isolated_init_invocation_with_absolute_paths(self):
        cmd = init_launch.build_command("/w/demo_ws", "/w/cfg/config.toml")
        self.assertEqual(shlex.split(cmd), ["python3", "-I", INIT_PY, "--ws", "/w/demo_ws", "--config", "/w/cfg/config.toml"])

    def test_relative_paths_become_absolute(self):
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                cmd = init_launch.build_command("ws", "cfg.toml")
            finally:
                os.chdir(cwd)
        toks = shlex.split(cmd)
        self.assertEqual(toks[toks.index("--ws") + 1], os.path.abspath(os.path.join(d, "ws")))
        self.assertTrue(os.path.isabs(toks[toks.index("--config") + 1]))
        self.assertTrue(os.path.isabs(toks[2]))

    def test_config_is_optional(self):
        self.assertNotIn("--config", init_launch.build_command("/w/demo_ws"))

    def test_clone_can_be_given_and_is_used_for_the_init_path(self):
        cmd = init_launch.build_command("/w/ws", clone="/opt/my clone")
        self.assertEqual(shlex.split(cmd)[2], "/opt/my clone/herdr-tracks/init/init.py")

    def test_quoting_is_shell_safe_for_spaces_and_special_characters(self):
        nasty = ["/w/my ws", "/w/it's here", "/w/a;b&c|d", "/w/$HOME/`id`", "/w/a\"b", "/w/ünï cödé", "/w/*?[x]", "/w/a#b", "/w/(x)"]
        for ws in nasty:
            with self.subTest(ws=ws):
                cmd = init_launch.build_command(ws, ws + "/c f.toml")
                self.assertEqual(shlex.split(cmd)[3:], ["--ws", ws, "--config", ws + "/c f.toml"])
                tail = cmd.split(" -I ", 1)[1]
                p = subprocess.run(["sh", "-c", "printf '%s\\n' " + tail], capture_output=True, text=True)    # 真的 shell 解析後必須逐字還原
                self.assertEqual(p.stdout.split("\n")[:-1], [INIT_PY, "--ws", ws, "--config", ws + "/c f.toml"])

    def test_command_never_contains_apply_yes_or_newlines(self):
        cmd = init_launch.build_command("/w/demo_ws", "/w/c.toml")
        for bad in FORBIDDEN_FLAGS + ("\n", "\r"):
            self.assertNotIn(bad, cmd)

    def test_refuses_input_that_would_smuggle_consent_flags_or_line_breaks(self):
        for ws in ("/w/--apply", "/w/x --yes", "/w/a\nb", "/w/a\rb", "/w/a\x1bb", "/w/a\x00b", "/w/a\tb", "/w/--apply=1"):
            with self.subTest(ws=ws):
                with self.assertRaises(init_launch.LaunchError):
                    init_launch.build_command(ws)
        with self.assertRaises(init_launch.LaunchError):
            init_launch.build_command("/w/ws", "/c/--yes.toml")
        with self.assertRaises(init_launch.LaunchError):
            init_launch.build_command("/w/ws", "/c/a\nb.toml")
        with self.assertRaises(init_launch.LaunchError):
            init_launch.build_command("")


class PrintModeTest(unittest.TestCase):
    def test_default_is_print_a_single_line_and_touches_no_herdr(self):
        def boom(argv):
            raise AssertionError(f"herdr must not be called in print mode: {argv}")
        rc, out, err = run_main(["--ws", "/w/demo_ws", "--config", "/w/c.toml"], h=boom)
        self.assertEqual(rc, 0)
        self.assertEqual(out, init_launch.build_command("/w/demo_ws", "/w/c.toml") + "\n")
        self.assertEqual(len(out.splitlines()), 1)
        self.assertEqual(err, "")

    def test_explicit_print_flag_is_the_same(self):
        a = run_main(["--ws", "/w/demo_ws", "--print"], h=lambda argv: (1, ""))
        b = run_main(["--ws", "/w/demo_ws"], h=lambda argv: (1, ""))
        self.assertEqual(a, b)

    def test_works_in_an_agent_environment_because_it_only_prepares_the_command(self):
        rc, out, _ = run_main(["--ws", "/w/demo_ws"], h=lambda argv: (1, ""), env={"HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(rc, 0)
        self.assertIn("init.py", out)
        for bad in FORBIDDEN_FLAGS:
            self.assertNotIn(bad, out)

    def test_bad_input_exits_2_with_a_reason_and_prints_no_command(self):
        rc, out, err = run_main(["--ws", "/w/a\nb"])
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("init_launch", err)


class HerdrModeTest(unittest.TestCase):
    def go(self, h, extra=(), env=None):
        return run_main(["--ws", "/w/demo_ws", "--config", "/w/c.toml", "--herdr", *extra], h=h, env=env)

    def test_new_tab_labelled_init_gets_the_command_in_its_root_pane_without_enter(self):
        h = FakeHerdr()
        h.add_tab("other")
        rc, out, err = self.go(h)
        self.assertEqual(rc, 0, err)
        create = calls_with(h, "tab", "create")
        self.assertEqual(len(create), 1)
        self.assertEqual(create[0][create[0].index("--label") + 1], "init")
        self.assertEqual(create[0][create[0].index("--workspace") + 1], "w1")
        cmd = init_launch.build_command("/w/demo_ws", "/w/c.toml")
        self.assertEqual(len(h.texts), 1)
        pane, text = h.texts[0]
        self.assertEqual(text, cmd)
        new_tab = [t for t, v in h.tabs.items() if v["label"] == "init"][0]
        self.assertEqual(pane, h.tabs[new_tab]["root"].id)
        self.assertIn("press Enter", out)

    def test_nothing_sent_to_herdr_contains_enter_newline_or_control_characters(self):
        h = FakeHerdr()
        self.go(h)
        for c in h.calls:
            for a in c:
                self.assertFalse(any(ch in a for ch in "\n\r\x1b\x00"), c)
        self.assertEqual(calls_with(h, "pane", "run"), [])
        self.assertEqual(calls_with(h, "pane", "send-keys"), [])
        for _, text in h.texts:
            self.assertNotIn("\n", text)
            self.assertNotIn("\r", text)
            self.assertTrue(text.isprintable())

    def test_existing_init_tab_is_reused_in_a_new_pane_not_recreated(self):
        h = FakeHerdr()
        tid, p0 = h.add_tab("\U000f0e36 init")            # herdr 會在標籤前加圖示
        rc, out, err = self.go(h)
        self.assertEqual(rc, 0, err)
        self.assertEqual(calls_with(h, "tab", "create"), [])
        self.assertEqual(len([t for t in h.tabs.values() if t["label"].endswith("init")]), 1)
        split = calls_with(h, "pane", "split")
        self.assertEqual(len(split), 1)
        self.assertIn("--no-focus", split[0])
        self.assertEqual(len(h.texts), 1)
        self.assertNotEqual(h.texts[0][0], p0)             # 不把指令打進既有 pane（那可能是使用者或 agent 的 pane）
        self.assertEqual(h._tab_of(h.texts[0][0]), tid)

    def test_similar_labels_are_not_treated_as_the_init_tab(self):
        h = FakeHerdr()
        for label in ("init2", "my-init-notes", "i7", "reinit"):
            h.add_tab(label)
        self.go(h)
        self.assertEqual(len(calls_with(h, "tab", "create")), 1)

    def test_never_steals_focus(self):
        for existing in (False, True):
            h = FakeHerdr()
            if existing:
                h.add_tab("init")
            self.go(h)
            for c in h.calls:
                self.assertNotIn("--focus", c)
            for c in calls_with(h, "tab", "create") + calls_with(h, "pane", "split"):
                self.assertIn("--no-focus", c)
            self.assertEqual(calls_with(h, "tab", "focus") + calls_with(h, "pane", "focus"), [])

    def test_other_tabs_and_panes_are_left_alone(self):
        h = FakeHerdr()
        _, other_pane = h.add_tab("i7")
        h.add_agent("i7-claude-lead", other_pane)
        self.go(h)
        self.assertFalse(any(c[:2] in (["tab", "close"], ["pane", "close"]) for c in h.calls))
        self.assertTrue(all(p != other_pane for p, _ in h.texts))
        self.assertEqual(len(h.agents), 1)

    def test_workspace_comes_from_the_flag_or_the_environment(self):
        h = FakeHerdr()
        self.go(h, extra=("--workspace", "w9"), env={})
        self.assertEqual(calls_with(h, "tab", "list")[0][-2:], ["--workspace", "w9"])
        h2 = FakeHerdr()
        self.go(h2, env={"HERDR_WORKSPACE_ID": "w3"})
        self.assertEqual(calls_with(h2, "tab", "list")[0][-2:], ["--workspace", "w3"])

    def test_works_in_an_agent_environment(self):
        h = FakeHerdr()
        rc, _, err = self.go(h, env={"HERDR_WORKSPACE_ID": "w1", "HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(h.texts), 1)


class FallbackTest(unittest.TestCase):
    def assert_prints_only_the_command(self, rc, out, err, reason_part=None):
        self.assertEqual(rc, 0)
        self.assertEqual(out, init_launch.build_command("/w/demo_ws", "/w/c.toml") + "\n")
        self.assertIn("herdr", err)
        if reason_part:
            self.assertIn(reason_part, err)

    def go(self, h, env=None):
        return run_main(["--ws", "/w/demo_ws", "--config", "/w/c.toml", "--herdr"], h=h, env=env)

    def test_herdr_binary_missing(self):
        def missing(argv):
            raise FileNotFoundError("herdr")
        self.assert_prints_only_the_command(*self.go(missing))

    def test_herdr_returns_an_error(self):
        h = FakeHerdr(fail=("tab list",))
        self.assert_prints_only_the_command(*self.go(h))
        self.assertEqual(h.texts, [])

    def test_no_workspace_known(self):
        h = FakeHerdr()
        self.assert_prints_only_the_command(*self.go(h, env={}), reason_part="workspace")
        self.assertEqual(h.calls, [])

    def test_send_text_failure_after_creating_the_tab_still_prints_the_command(self):
        h = FakeHerdr(fail=("pane send-text",))
        self.assert_prints_only_the_command(*self.go(h))

    def test_unparsable_output(self):
        self.assert_prints_only_the_command(*self.go(lambda argv: (0, "not json")))

    def test_tab_create_without_root_pane(self):
        self.assert_prints_only_the_command(*self.go(lambda argv: (0, json.dumps({"result": {"tabs": []}}))))


class CliTest(unittest.TestCase):
    def run_cli(self, *args, env=None):
        e = {"PATH": "/nonexistent", "PYTHONDONTWRITEBYTECODE": "1"}
        e.update(env or {})
        return subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=e)

    def test_script_prints_one_line_with_no_consent_flags(self):
        p = self.run_cli("--ws", "/w/my ws", "--config", "/w/c.toml")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(p.stdout.splitlines()), 1)
        self.assertEqual(shlex.split(p.stdout)[2:5], [INIT_PY, "--ws", "/w/my ws"])
        for bad in FORBIDDEN_FLAGS:
            self.assertNotIn(bad, p.stdout)

    def test_herdr_not_installed_falls_back_to_printing(self):
        p = self.run_cli("--ws", "/w/demo_ws", "--herdr", env={"HERDR_WORKSPACE_ID": "w1"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(p.stdout.splitlines()), 1)
        self.assertIn("herdr", p.stderr)

    def test_consent_flags_are_not_accepted_and_abbreviations_are_off(self):
        for args in (["--apply"], ["--yes"], ["--app"], ["--ye"], ["--apply", "--yes"], ["--pri"]):
            p = self.run_cli("--ws", "/w/demo_ws", *args)
            self.assertEqual(p.returncode, 2, args)
            self.assertEqual(p.stdout, "")

    def test_runs_in_an_agent_environment(self):
        p = self.run_cli("--ws", "/w/demo_ws", env={"HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_writes_nothing(self):
        with tempfile.TemporaryDirectory() as ws:
            before = sorted(os.listdir(ws))
            p = self.run_cli("--ws", ws, "--config", os.path.join(ws, "c.toml"))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(sorted(os.listdir(ws)), before)


class SourceAndPolicyTest(unittest.TestCase):
    def test_source_never_uses_pane_run_or_send_keys(self):
        with open(SCRIPT, encoding="utf-8") as f:
            src = f.read()
        for bad in ("send-keys", '"run"', "'run'"):
            self.assertNotIn(bad, src)

    def test_policy_does_not_loosen_init_apply_yes_and_allows_the_launcher(self):
        pol = policy.load()
        ctx = {"worktree": "/w/demo_ws/worktree/7/x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "skill": "/w/skill", "config_dir": "/w/cfg"}
        for role in ("coordinator", "admin", "lead", "builder", "tester", "reviewer", "researcher", "supervisor"):
            for cmd in ("python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --apply --yes",
                        "python3 -I herdr-tracks/init/init.py --ws /w/demo_ws --yes"):
                self.assertEqual(policy.decide_command(pol, role, cmd, ctx, ctx["worktree"])[0], "deny", (role, cmd))
            for cmd in ("python3 -I herdr-tracks/init/init_launch.py --ws /w/demo_ws --config /w/c.toml",
                        "python3 -I herdr-tracks/init/init_launch.py --ws /w/demo_ws --herdr"):
                self.assertEqual(policy.decide_command(pol, role, cmd, ctx, ctx["worktree"])[0], "allow", (role, cmd))


if __name__ == "__main__":
    unittest.main()
