import io
import json
import os
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, complete_marker, fake_gh_login
from test_use_check_coordinator import CFG

import coordinator
import guided
import team_layout


def setUpModule():
    fake_gh_login()


class SpaceCase(WsCase):
    def setUp(self):
        super().setUp()
        self.record = Path(guided.settings_path(self.ws, "herdr_space"))
        self.spaces = [{"workspace_id": "w1", "label": "env"}, {"workspace_id": "w7", "label": "project"}]
        run = subprocess.run

        def fake_run(argv, *args, **kwargs):
            if isinstance(argv, list) and os.path.basename(argv[0]) == "herdr":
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


class DispatchSpaceTest(SpaceCase):
    def test_dispatch_routes_lead_to_configured_space(self):
        self.configure("project")
        complete_marker(self.ws, home=self.home)
        cfg = Path(self.tmp, "config.toml")
        cfg.write_text(CFG, encoding="utf-8")
        argv = ["dispatch", "--config", str(cfg), "--issue", "7", "--slug", "demo", "--ws", self.ws,
                "--cwd", self.tmp, "--state", os.path.join(self.tmp, "state.json")]
        with patch.dict(os.environ, HOME=self.home, HERDR_WORKSPACE_ID="w1"), \
                patch.object(team_layout, "ensure_slot", side_effect=SystemExit("slot")) as slot, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "slot"):
                coordinator.main(argv, now=100)
        self.assertEqual(slot.call_args.kwargs["workspace"], "w7")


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


class DispatchMissingSpaceTest(SpaceCase):
    def test_dispatch_never_falls_back_to_another_space(self):
        complete_marker(self.ws, home=self.home)
        cfg = Path(self.tmp, "config.toml")
        cfg.write_text(CFG, encoding="utf-8")
        argv = ["dispatch", "--config", str(cfg), "--issue", "7", "--slug", "demo", "--ws", self.ws,
                "--cwd", self.tmp, "--state", os.path.join(self.tmp, "state.json")]
        self.spaces.append({"workspace_id": "w8", "label": "project"})
        for value in ("deleted", "project"):
            with self.subTest(value=value):
                self.configure(value)
                with patch.dict(os.environ, HOME=self.home, HERDR_WORKSPACE_ID="w1"), \
                        patch.object(team_layout, "ensure_slot", side_effect=SystemExit("slot")) as slot, \
                        redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    try:
                        coordinator.main(argv, now=100)
                    except SystemExit:
                        pass
                slot.assert_not_called()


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

