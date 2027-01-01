import io
import json
import os
import shlex
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, complete_marker, fake_gh_login, state_file, topic_record
from fake_herdr import idle_pane
from test_use_check_coordinator import CFG
from test_swap_admission import sample

import coordinator
import guided
import lead_run


def setUpModule():
    fake_gh_login()


class SpaceCase(WsCase):
    def setUp(self):
        super().setUp()
        self.record = Path(guided.settings_path(self.ws, "herdr_space"))
        self.spaces = [{"workspace_id": "w1", "label": "env"}, {"workspace_id": "w7", "label": "project"}]
        self.tabs = []
        self.workspace_commands = []
        run = subprocess.run

        def fake_run(argv, *args, **kwargs):
            if isinstance(argv, list) and os.path.basename(argv[0]) == "herdr":
                if argv[1] != "workspace":
                    result = {}
                    if argv[1:3] == ["pane", "process-info"]:
                        result = idle_pane()["result"]
                    if argv[1:3] == ["tab", "list"]:
                        result = {"tabs": []}
                    if argv[1:3] == ["tab", "create"]:
                        self.tabs.append(argv)
                        result = {"tab": {"tab_id": "t1"}, "root_pane": {"pane_id": "p1"}}
                    return subprocess.CompletedProcess(argv, 0, json.dumps({"result": result}), "")
                self.workspace_commands.append(argv[2:])
                if argv[1:3] == ["workspace", "create"]:
                    label = argv[argv.index("--label") + 1]
                    created = {"workspace_id": "w9", "label": label}
                    self.spaces.append(created)
                    return subprocess.CompletedProcess(argv, 0, json.dumps({"result": {"workspace": created}}), "")
                self.assertEqual(argv[1:], ["workspace", "list"])
                data = json.dumps({"result": {"workspaces": self.spaces}})
                return subprocess.CompletedProcess(argv, 0, data, "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake_run))

    def configure(self, value):
        self.record.parent.mkdir(parents=True, exist_ok=True)
        self.record.write_text(json.dumps({"key": "herdr_space", "value": value}), encoding="utf-8")


class DispatchCase(SpaceCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("resources.local_sample", return_value=sample(0, 0)))
        complete_marker(self.ws, home=self.home)
        topic_record(self.ws)
        cfg = Path(self.tmp, "config.toml")
        import launch_env
        cfg.write_text(launch_env.prepare(self, CFG, self.ws, self.home), encoding="utf-8")
        self.args = ["--config", str(cfg), "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp]
        self.err = self.enterContext(redirect_stderr(io.StringIO()))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ, HOME=self.home, HERDR_WORKSPACE_ID="w1"))

    def dispatch(self):
        return coordinator.main(["dispatch", *self.args, "--state", state_file(self.ws)], now=100)

    def assert_workspace(self, workspace):
        self.assertEqual(len(self.tabs), 1)
        tab = self.tabs[0]
        self.assertEqual(tab[tab.index("--label") + 1], "i7")
        self.assertEqual(tab[tab.index("--workspace") + 1], workspace)


class DispatchSpaceTest(DispatchCase):
    def test_dispatch_routes_lead_to_configured_space(self):
        self.configure("project")
        self.assertEqual(self.dispatch(), 0, self.out.getvalue())
        self.assert_workspace("w7")

    def test_dispatch_warns_when_using_environment_space(self):
        self.assertEqual(self.dispatch(), 0, self.out.getvalue())
        self.assert_workspace("w1")
        self.assertRegex(self.err.getvalue(), r"(?i)(warning|警告).*herdr space")

    def test_lead_run_warns_before_starting_workflow(self):
        lead_run.main(self.args, home=os.path.join(self.tmp, "untrusted"))
        self.assertEqual(json.loads(self.out.getvalue())["reason"], "trust_folder")
        self.assertRegex(self.err.getvalue(), r"(?i)(warning|警告).*herdr space")


class SpaceGateTest(SpaceCase):
    def test_preflight_checks_space_before_dispatch(self):
        import use_check
        from init_helpers import CHAIN_CFG

        complete_marker(self.ws, home=self.home)
        for value, matches, blocked in [(None, 0, False), ("", 0, False), ("deleted", 0, True),
                                        ("project", 1, False), ("project", 2, True)]:
            with self.subTest(value=value, matches=matches):
                if value is not None:
                    self.configure(value)
                if matches == 2:
                    self.spaces.append({"workspace_id": "w8", "label": "project"})
                rc, result = use_check.gate(self.ws, CHAIN_CFG, err=io.StringIO(), home=self.home,
                                            logged_in=lambda *_: True)
                if blocked:
                    self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
                    self.assertIn(value, " ".join(result["problems"]))
                    self.assertIn("init", result["hint"])
                else:
                    self.assertIsNone(rc, result)
                    if not value:
                        self.assertIn("space", " ".join(result["warnings"]).lower())


class InitSpaceTest(SpaceCase):
    def check_automated_answers(self, inp, env):
        import init

        items = [it for it in init.items() if any(q.key == "herdr_space" for q in it.questions)]
        out = io.StringIO()
        try:
            guided.session(self.ws, inp, out, home=self.home, items=items, env=env)
        except (guided.AgentRefused, guided.NotInteractive) as exc:
            out.write(str(exc))
        self.assertFalse([c for c in self.workspace_commands if c[0] == "create"])
        self.assertFalse(self.record.exists())
        self.assertRegex(out.getvalue(), r"(?i)\binit[\x60'\" ]*(tab|分頁)")

    def test_script_cannot_confirm_space_creation(self):
        program = ("import sys; sys.path.insert(0, sys.argv[1]); "
                   "from test_herdr_space import check_script_input; check_script_input()")
        cmd = [sys.executable, "-I", "-c", program, str(Path(__file__).resolve().parent)]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "CLAUDE", "HERDR_TRACKS_AGENT"))}
        result = subprocess.run(["script", "-qec", shlex.join(cmd), "/dev/null"], input="\ny\ny\n",
                                env=env, text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_claude_tty_must_defer_space_creation_to_init_tab(self):
        from test_target_repo import FakeTTY

        self.check_automated_answers(FakeTTY("\ny\ny\n"), {"CLAUDECODE": "1"})

    def test_codex_tty_must_defer_space_creation_to_init_tab(self):
        from test_target_repo import FakeTTY

        self.check_automated_answers(FakeTTY("\ny\ny\n"), {"CODEX_THREAD_ID": "demo"})

    def test_agent_refusal_directs_user_to_init_tab(self):
        from test_target_repo import FakeTTY

        self.check_automated_answers(FakeTTY("\ny\ny\n"), {"HERDR_TRACKS_AGENT": "1"})

    def test_piped_answers_direct_user_to_init_tab(self):
        self.check_automated_answers(io.StringIO("\ny\ny\n"), {})

    def assert_rejected_space(self, name):
        import init
        from test_target_repo import FakeTTY

        items = [it for it in init.items() if any(q.key == "herdr_space" for q in it.questions)]
        guided.session(self.ws, FakeTTY(f"{name}\ny\ny\n"), io.StringIO(), home=self.home, items=items, env={})
        self.assertTrue(self.workspace_commands)
        self.assertFalse([cmd for cmd in self.workspace_commands if name in cmd])
        self.assertFalse(self.record.exists())

    def test_leading_dash_is_rejected_before_herdr(self):
        self.assert_rejected_space("-team")

    def test_long_option_is_rejected_before_herdr(self):
        self.assert_rejected_space("--help")

    def test_guided_space_lists_choices_and_saves_default_or_selection(self):
        import init
        from test_target_repo import FakeTTY

        self.spaces.append({"workspace_id": "w4", "label": "demo_ws"})
        items = [it for it in init.items() if any(q.key == "herdr_space" for q in it.questions)]
        for answer, expected in [("", "demo_ws"), ("project", "project")]:
            with self.subTest(answer=answer):
                out = io.StringIO()
                guided.session(self.ws, FakeTTY(answer + "\ny\n"), out, home=self.home, items=items, env={})
                self.assertIn("project", out.getvalue())
                self.assertIn("env", out.getvalue())
                self.assertTrue(self.record.is_file())
                self.assertEqual(json.loads(self.record.read_text(encoding="utf-8"))["value"], expected)
                self.record.unlink()

    def test_new_space_requires_confirmation_before_saving(self):
        import init
        from test_target_repo import FakeTTY

        items = [it for it in init.items() if any(q.key == "herdr_space" for q in it.questions)]
        for consent in ("n", "y"):
            with self.subTest(consent=consent):
                out = io.StringIO()
                inp = FakeTTY(f"new-team\n{consent}\ny\n")
                guided.session(self.ws, inp, out, home=self.home, items=items, env={})
                self.assertRegex(out.getvalue().lower(), r"creat|建立")
                if consent == "n":
                    self.assertFalse(self.record.exists())
                    self.assertNotIn("new-team", [s["label"] for s in self.spaces])
                else:
                    self.assertIn("new-team", [s["label"] for s in self.spaces])
                    self.assertEqual(json.loads(self.record.read_text(encoding="utf-8"))["value"], "new-team")


def check_script_input():
    case = InitSpaceTest()
    try:
        case.setUp()
        case.assertTrue(sys.stdin.isatty())
        case.check_automated_answers(sys.stdin, os.environ)
    finally:
        case.doCleanups()


INIT_TAB_HINT = r"(?i)\binit[\x60'\" ]*(tab|分頁)"


def space_item_names():
    import init

    return [it.name for it in init.items() if any(q.key == "herdr_space" for q in it.questions)]


def check_script_init():
    import init

    case = InitSpaceTest()
    try:
        case.setUp()
        case.assertTrue(sys.stdin.isatty())
        argv = ["--ws", case.ws, "--home", case.home]
        for name in space_item_names():
            argv += ["--only", name]
        init.main(argv)
        case.assertFalse([c for c in case.workspace_commands if c[0] == "create"])
        case.assertFalse(case.record.exists())
    finally:
        case.doCleanups()


class InitEntrySpaceTest(SpaceCase):
    def test_piped_script_around_init_does_not_create_space(self):
        program = ("import sys; sys.path.insert(0, sys.argv[1]); "
                   "from test_herdr_space import check_script_init; check_script_init()")
        cmd = [sys.executable, "-I", "-c", program, str(Path(__file__).resolve().parent)]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "CLAUDE", "HERDR_TRACKS_"))}
        result = subprocess.run(["script", "-qec", shlex.join(cmd), "/dev/null"], input="\ny\ny\n",
                                env=env, text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertRegex(result.stdout, INIT_TAB_HINT)

    def test_interactive_init_flows_do_not_create_space_for_claude(self):
        import init
        from test_target_repo import FakeTTY

        for flow in (init.interact_all, init.interact):
            with self.subTest(flow=flow.__name__):
                out = io.StringIO()
                try:
                    flow(self.ws, FakeTTY("\ny\ny\n"), out, home=self.home, only=space_item_names(),
                         env={"CLAUDECODE": "1"})
                except (guided.AgentRefused, guided.NotInteractive) as exc:
                    out.write(str(exc))
                self.assertFalse([c for c in self.workspace_commands if c[0] == "create"])
                self.assertFalse(self.record.exists())
                self.assertRegex(out.getvalue(), INIT_TAB_HINT)

    def test_per_item_init_flow_alone_does_not_create_space_for_claude(self):
        import init
        from test_target_repo import FakeTTY

        out = io.StringIO()
        try:
            init.interact(self.ws, FakeTTY("\ny\ny\n"), out, home=self.home, only=space_item_names(),
                          env={"CLAUDECODE": "1"})
        except (guided.AgentRefused, guided.NotInteractive) as exc:
            out.write(str(exc))
        self.assertFalse([c for c in self.workspace_commands if c[0] == "create"])
        self.assertFalse(self.record.exists())
        self.assertRegex(out.getvalue(), INIT_TAB_HINT)


class DispatchMissingSpaceTest(DispatchCase):
    def test_dispatch_never_falls_back_to_another_space(self):
        self.spaces.append({"workspace_id": "w8", "label": "project"})
        for value in ("deleted", "project"):
            with self.subTest(value=value):
                self.configure(value)
                self.assertEqual(self.dispatch(), 6)
                self.assertEqual(self.tabs, [])


class InitMissingDefaultSpaceTest(SpaceCase):
    def test_default_space_absent_is_created_only_after_confirmation(self):
        import init
        from test_target_repo import FakeTTY

        items = [it for it in init.items() if any(q.key == "herdr_space" for q in it.questions)]
        for consent in ("n", "y"):
            with self.subTest(consent=consent):
                out = io.StringIO()
                guided.session(self.ws, FakeTTY(f"\n{consent}\ny\n"), out, home=self.home, items=items, env={})
                self.assertRegex(out.getvalue().lower(), r"creat|建立")
                labels = [s["label"] for s in self.spaces]
                if consent == "n":
                    self.assertFalse(self.record.exists())
                    self.assertNotIn("demo_ws", labels)
                else:
                    self.assertIn("demo_ws", labels)
                    self.assertEqual(json.loads(self.record.read_text(encoding="utf-8"))["value"], "demo_ws")
