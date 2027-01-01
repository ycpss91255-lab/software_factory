import fcntl
import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import coordinator
import herdr_drive as hd
import lead
from test_shell_ready import SlowShellHerdr, drive_args, run_ensure
from test_coordinator_cli import Env, cli, setUpModule  # noqa: F401


class RunningLead(Env):
    def test_dispatch_keeps_locked_lead_running(self):
        ws = Path(self.tmp, "p_ws")
        box = ws / ".box"
        box.mkdir(exist_ok=True)
        table = coordinator.StatusTable()
        table.dispatched(7, 1)
        table.save(self.state)
        launch = mock.Mock(return_value="i7-claude-lead")
        run = mock.Mock(return_value=(0, "{}"))
        with (box / "lead-7.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                           "--ws", str(ws), "--cwd", self.tmp, "--state", self.state],
                          launcher=launch, run=run, now=5)
        self.assertEqual(rc, 0, out)
        launch.assert_not_called()
        for call in run.call_args_list:
            self.assertTrue({"run", "send", "close", "start"}.isdisjoint(call.args[0]), call)
        self.assertIn("已在執行", out)
        self.assertNotIn("blocked", out)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "進行中")

    def test_dispatch_keeps_lead_that_locks_during_idle_check(self):
        ws = Path(self.tmp, "p_ws")
        box = ws / ".box"
        box.mkdir(exist_ok=True)
        table = coordinator.StatusTable()
        table.dispatched(7, 1)
        table.save(self.state)
        pane = Pane(box, created=False, busy=True)
        with (box / "lead-7.lock").open("w") as lock:
            def herdr(*args, **kwargs):
                if args[:2] == ("pane", "process-info"):
                    fcntl.flock(lock, fcntl.LOCK_EX)
                return pane(*args, **kwargs)

            def launcher(*args, **kwargs):
                return lead.launch(*args, herdr=herdr, sleep=pane.sleep, **kwargs)
            with mock.patch("time.sleep", side_effect=pane.sleep):
                rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                               "--ws", str(ws), "--cwd", self.tmp, "--state", self.state],
                              launcher=launcher, run=mock.Mock(return_value=(0, "{}")), now=5)
        self.assertEqual(rc, 0, out)
        self.assertIn("已在執行", out)
        self.assertEqual(pane.typed, [])
        self.assertEqual(pane.closed, {})
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "進行中")


class Pane(SlowShellHerdr):
    def __init__(self, box, created=True, busy=False, ready_on=None):
        super().__init__(ready_at=0, executes=False)
        self.box, self.busy = box, busy
        self.ready_on = ready_on
        self.panes = [] if created else ["p0"]
        self.closed = {}

    def create_tab(self):
        if len(self.panes) >= 50:
            raise AssertionError("連續 50 次仍未停止")
        pane = f"p{len(self.panes)}"
        self.panes.append(pane)
        self.executes = len(self.panes) == self.ready_on
        return {"result": {"tab": {"tab_id": pane}, "root_pane": {"pane_id": pane}}}

    def __call__(self, *args, **kwargs):
        live = [p for p in self.panes if p not in self.closed]
        if args[:2] == ("tab", "list"):
            return {"result": {"tabs": [{"tab_id": p, "label": "i7"} for p in live]}}
        if args[:2] == ("tab", "create"):
            return self.create_tab()
        if args[:2] == ("pane", "list"):
            return {"result": {"panes": [{"tab_id": p, "pane_id": p} for p in live]}}
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": []}}
        if args[:2] == ("pane", "layout"):
            rect = {"x": 0, "y": 0, "width": 120, "height": 60}
            return {"result": {"layout": {"panes": [{"pane_id": args[-1], "rect": rect}]}}}
        if args[:2] == ("pane", "process-info"):
            pid, name = (4243, "sleep") if self.busy else (4242, "fish")
            info = {"shell_pid": 4242, "foreground_process_group_id": pid,
                    "foreground_processes": [{"name": name, "pid": pid}]}
            return {"result": {"process_info": info}}
        if args[:2] == ("pane", "read"):
            return {"result": {"text": "screen-trace GH_TOKEN=fixtureSensitiveValue123"}}
        if args[:2] == ("pane", "close"):
            self.closed[args[2]] = {p: p.read_text() for p in self.box.rglob("*") if p.is_file()}
        return super().__call__(*args, **kwargs)


class Launch(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir(), "demo_ws")
        self.box = self.ws / ".box"
        self.box.mkdir(parents=True)

    def launch(self, pane):
        with mock.patch("time.sleep", side_effect=pane.sleep):
            return lead.launch(7, "cfg.toml", "ws1", str(self.ws), "acct", coordinator="coord-main",
                               herdr=pane, sleep=pane.sleep, box=str(self.box), cmd="lead_run.py")

    def test_unknown_foreground_receives_no_input(self):
        missing = {"result": {"process_info": {"shell_pid": 4242}}}
        for created, response in ((True, {"error": "unavailable"}), (True, missing), (False, missing)):
            with self.subTest(created=created, response=response):
                class UnknownPane(Pane):
                    def __call__(self, *args, **kwargs):
                        if args[:2] == ("pane", "process-info"):
                            return response
                        return super().__call__(*args, **kwargs)

                pane = UnknownPane(self.box, created=created, ready_on=1)
                pane.executes = True
                error = None
                try:
                    self.launch(pane)
                except hd.ShellNotReady as exc:
                    error = exc
                if not created:
                    self.assertEqual(pane.closed, {})
                self.assertEqual(pane.typed, [])
                self.assertIsNotNone(error)

    def test_foreground_without_pids_receives_no_input(self):
        for created in (True, False):
            for program in ({}, {"name": "sleep"}):
                with self.subTest(created=created, program=program):
                    class NoPidPane(Pane):
                        def __call__(self, *args, **kwargs):
                            if args[:2] == ("pane", "process-info"):
                                return {"result": {"process_info": {"foreground_processes": [program]}}}
                            return super().__call__(*args, **kwargs)

                    self.setUp()
                    pane = NoPidPane(self.box, created=created, ready_on=1)
                    pane.executes = True
                    error = None
                    try:
                        self.launch(pane)
                    except hd.ShellNotReady as exc:
                        error = exc
                    self.assertEqual(pane.typed, [])
                    self.assertIsNotNone(error)
                    if not created:
                        self.assertEqual(pane.closed, {})

    def test_new_pane_with_sleep_receives_no_input_or_retry(self):
        pane = Pane(self.box, busy=True)
        with self.assertRaises(RuntimeError) as error:
            self.launch(pane)
        self.assertEqual(pane.typed, [])
        self.assertEqual(pane.panes, ["p0"])
        self.assertIn("sleep", str(error.exception))
        self.assertNotIn("負載過高", str(error.exception))

    def test_new_pane_briefly_busy_runs_lead_in_same_pane(self):
        class StartingShell(Pane):
            def __call__(self, *args, **kwargs):
                got = super().__call__(*args, **kwargs)
                if args[:2] == ("pane", "process-info"):
                    self.busy = False
                return got

        pane = StartingShell(self.box, busy=True, ready_on=1)
        self.launch(pane)
        self.assertEqual(pane.panes, ["p0"])
        self.assertEqual(pane.closed, {})
        self.assertEqual([cmd for _, cmd in pane.typed][1:], ["lead_run.py"])

    def test_reused_pane_preserved_without_input_on_process_error(self):
        class UnknownForeground(Pane):
            def __call__(self, *args, **kwargs):
                if args[:2] == ("pane", "process-info"):
                    self.calls.append((self.now, args))
                    return {"error": "process-info unavailable"}
                return super().__call__(*args, **kwargs)

        pane = UnknownForeground(self.box, created=False)
        with self.assertRaises(RuntimeError):
            self.launch(pane)
        self.assertTrue(pane.times("pane", "process-info", "--pane", "p0"))
        self.assertEqual(pane.typed, [])
        self.assertEqual(pane.closed, {})
        self.assertEqual(pane.panes, ["p0"])

    def test_busy_foreground_before_lock_receives_no_input(self):
        pane = Pane(self.box, created=False, busy=True)
        with self.assertRaises(RuntimeError) as error:
            self.launch(pane)
        self.assertEqual(pane.typed, [])
        self.assertEqual(pane.closed, {})
        self.assertEqual(pane.panes, ["p0"])
        self.assertIn("sleep", str(error.exception))
        self.assertNotIn("負載過高", str(error.exception))

    def test_busy_error_hides_foreground_token_before_init_and_at_timeout(self):
        secret = "fixtureProcessValue123"

        class SensitivePane(Pane):
            def __call__(self, *args, **kwargs):
                self.busy = self.busy or bool(self.typed)
                response = super().__call__(*args, **kwargs)
                if self.busy and args[:2] == ("pane", "process-info"):
                    process = response["result"]["process_info"]["foreground_processes"][0]
                    process["name"] = f"worker GH_TOKEN={secret}"
                return response

        for before_init in (True, False):
            with self.subTest(before_init=before_init):
                pane = SensitivePane(self.box, created=False, busy=before_init)
                with self.assertRaises(hd.PaneBusy) as error:
                    self.launch(pane)
                self.assertEqual(len(pane.typed), 0 if before_init else 1)
                message = str(error.exception)
                self.assertIn("worker", message)
                self.assertNotIn(secret, message)

    def test_program_found_at_timeout_is_named_without_retry(self):
        class LateProgram(Pane):
            def __call__(self, *args, **kwargs):
                self.busy = bool(self.typed)
                return super().__call__(*args, **kwargs)

        for created in (True, False):
            with self.subTest(created=created):
                self.setUp()
                pane = LateProgram(self.box, created=created)
                with self.assertRaises(hd.ShellNotReady) as error:
                    self.launch(pane)
                self.assertEqual(len(pane.typed), 1)
                self.assertEqual(pane.panes, ["p0"])
                self.assertEqual(list(pane.closed), ["p0"] if created else [])
                self.assertIn("sleep", str(error.exception))
                self.assertNotIn("負載過高", str(error.exception))

    def test_timeout_saves_redacted_screen_and_process_before_close(self):
        pane = Pane(self.box)
        with self.assertRaises(hd.ShellNotReady):
            self.launch(pane)
        self.assertIn("p0", pane.closed)
        saved = "\n".join(pane.closed["p0"].values())
        self.assertIn("screen-trace", saved)
        self.assertIn("fish", saved)
        self.assertNotIn("fixtureSensitiveValue123", saved)

    def test_timeout_scene_hides_token_in_other_notations(self):
        value = "fixtureSensitiveValue456"
        for line in (f"set -gx GH_TOKEN {value}", f'{{"token": "{value}"}}', f"Authorization: Bearer {value}"):
            class Screen(Pane):
                def __call__(self, *args, **kwargs):
                    if args[:2] == ("pane", "read"):
                        return {"result": {"text": f"screen-trace {line}"}}
                    return super().__call__(*args, **kwargs)

            with self.subTest(line=line):
                self.setUp()
                pane = Screen(self.box)
                with self.assertRaises(hd.ShellNotReady):
                    self.launch(pane)
                saved = "\n".join(pane.closed["p0"].values())
                self.assertIn("screen-trace", saved)
                self.assertNotIn(value, saved)

    def test_retry_runs_lead_once_on_second_ready_pane(self):
        pane = Pane(self.box, ready_on=2)
        try:
            self.launch(pane)
        except hd.ShellNotReady as exc:
            self.fail(str(exc))
        self.assertEqual(pane.panes, ["p0", "p1"])
        self.assertEqual(list(pane.closed), ["p0"])
        jobs = [args for _, args in pane.calls if args[:2] == ("pane", "run") and args[3] == "lead_run.py"]
        self.assertEqual(jobs, [("pane", "run", "p1", "lead_run.py")])

    def test_repeated_timeout_stops_and_reports_saved_path(self):
        pane = Pane(self.box)
        with self.assertRaises(hd.ShellNotReady) as error:
            self.launch(pane)
        self.assertGreater(len(pane.panes), 1)
        self.assertEqual(list(pane.closed), pane.panes)
        self.assertFalse(any(cmd == "lead_run.py" for _, cmd in pane.typed))
        paths = [p for p in self.box.rglob("*") if p.is_file() and "screen-trace" in p.read_text()]
        self.assertTrue(any(str(p.relative_to(self.ws)) in str(error.exception) for p in paths),
                        str(error.exception))

    def test_timeout_preserves_reused_pane(self):
        pane = Pane(self.box, created=False)
        with self.assertRaises(hd.ShellNotReady):
            self.launch(pane)
        self.assertEqual(pane.closed, {})


class TokenScreen(Pane):
    TOKEN = "gh" + "p_" + "A" * 36

    def __call__(self, *args, **kwargs):
        if args[:2] == ("pane", "read"):
            return {"result": {"text": f"worker-trace {self.TOKEN}"}}
        return super().__call__(*args, **kwargs)


class TokenForeground(Pane):
    def __init__(self, box, name, before_init):
        super().__init__(box)
        self.name, self.before_init = name, before_init

    def __call__(self, *args, **kwargs):
        self.busy = self.before_init or bool(self.typed)
        response = super().__call__(*args, **kwargs)
        if self.busy and args[:2] == ("pane", "process-info"):
            response["result"]["process_info"]["foreground_processes"][0]["name"] = self.name
        return response


class Worker(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir(), "demo_ws")
        self.box = self.ws / ".box"
        self.box.mkdir(parents=True)

    def test_worker_timeout_saves_redacted_evidence_before_close(self):
        pane = TokenScreen(self.box)

        def run(argv, **kwargs):
            self.assertEqual(argv[0], "herdr")
            if argv[1:3] == ["agent", "get"]:
                return subprocess.CompletedProcess(argv, 1, "", "agent not found")
            response = pane(*argv[1:], check=False)
            return subprocess.CompletedProcess(argv, int("error" in response), json.dumps(response),
                                               response.get("error", ""))

        with mock.patch("subprocess.run", side_effect=run), mock.patch("time.sleep", side_effect=pane.sleep), \
                self.assertRaises(hd.ShellNotReady) as error:
            hd.ensure_agent(drive_args(cwd=str(self.ws), box=str(self.box)))
        files = pane.closed["pN"]
        saved = "\n".join(files.values())
        self.assertIn("worker-trace", saved)
        self.assertIn("fish", saved)
        self.assertNotIn(pane.TOKEN, saved)
        self.assertTrue(any(str(p.relative_to(self.ws)) in str(error.exception) for p in files), str(error.exception))

    def test_worker_busy_error_hides_foreground_token_before_init_and_at_timeout(self):
        for before_init in (True, False):
            with self.subTest(before_init=before_init):
                pane = TokenForeground(self.box, f"worker {TokenScreen.TOKEN}", before_init)
                with self.assertRaises(hd.PaneBusy) as error:
                    run_ensure(pane, drive_args(cwd=str(self.ws), box=str(self.box)))
                self.assertEqual(len(pane.typed), 0 if before_init else 1)
                self.assertIn("worker", str(error.exception))
                self.assertNotIn(TokenScreen.TOKEN, str(error.exception))


class DispatchTimeout(Env):
    def test_dispatch_reports_saved_path_after_repeated_timeout(self):
        ws = Path(self.tmp, "p_ws")
        box = ws / ".box"
        box.mkdir(exist_ok=True)
        pane = Pane(box)

        def launcher(*args, **kwargs):
            return lead.launch(*args, herdr=pane, sleep=pane.sleep, **kwargs)
        with mock.patch("time.sleep", side_effect=pane.sleep):
            rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                           "--ws", str(ws), "--cwd", self.tmp, "--state", self.state],
                          launcher=launcher, run=mock.Mock(return_value=(0, "{}")), now=5)
        self.assertEqual(rc, 5, out)
        paths = [p for p in box.rglob("*") if p.is_file() and "screen-trace" in p.read_text()]
        self.assertTrue(any(str(p.relative_to(ws)) in out for p in paths), out)

    def test_dispatch_output_hides_foreground_token_before_init_and_at_timeout(self):
        secret = "fixtureDispatchValue123"
        for before_init in (True, False):
            with self.subTest(before_init=before_init):
                self.setUp()
                ws = Path(self.tmp, "p_ws")
                box = ws / ".box"
                box.mkdir(exist_ok=True)
                pane = TokenForeground(box, f"worker GH_TOKEN={secret}", before_init)

                def launcher(*args, **kwargs):
                    return lead.launch(*args, herdr=pane, sleep=pane.sleep, **kwargs)
                with mock.patch("time.sleep", side_effect=pane.sleep):
                    rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                                   "--ws", str(ws), "--cwd", self.tmp, "--state", self.state],
                                  launcher=launcher, run=mock.Mock(return_value=(0, "{}")), now=5)
                self.assertEqual(rc, 5, out)
                self.assertEqual(len(pane.typed), 0 if before_init else 1)
                self.assertIn("worker", out)
                self.assertNotIn(secret, out)
