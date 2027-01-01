import json
import subprocess
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import coordinator  # noqa: E402
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402
import team_layout as tl  # noqa: E402
from test_no_prompt_suggestion import box_screen  # noqa: E402
from test_shell_ready import SlowShellHerdr, drive_args, run_ensure  # noqa: E402

BUSY = "agent_pane_busy"
OTHER = "agent_pane_not_found"


def herdr_body(code, pane="pL"):
    message = f"agent target pane {pane} is not an available shell" if code == BUSY else f"agent target pane {pane} not found"
    return json.dumps({"error": {"code": code, "message": message}, "id": "cli:agent:start"})


class BusyHerdr(SlowShellHerdr):
    def __init__(self, errors):
        super().__init__(ready_at=0.0)
        self.errors = list(errors)

    def __call__(self, *args, check=True):
        if args[:2] == ("agent", "start") and self.errors:
            self.calls.append((self.now, args))
            body = herdr_body(self.errors.pop(0), args[args.index("--pane") + 1])
            if check:
                raise RuntimeError(f"herdr {' '.join(args)} 失敗：{body}")
            return {"error": body}
        return super().__call__(*args, check=check)

    def starts(self):
        return len(self.times("agent", "start"))


class NewPaneHerdr(BusyHerdr):
    def __call__(self, *args, check=True):
        if args[:2] == ("pane", "layout"):
            pane = {"pane_id": "pA", "rect": {"width": 80, "height": 40}}
            return {"result": {"layout": {"panes": [pane]}}}
        if args[:2] == ("tab", "create"):
            return {"result": {"tab": {"tab_id": "t"}, "root_pane": {"pane_id": "pL"}}}
        if args[:2] == ("agent", "get"):
            return {"error": "agent not found"}
        if args[:2] == ("agent", "read"):
            return {"raw": box_screen()}
        return super().__call__(*args, check=check) or {"result": {}}


def start_worker(fake):
    def run(argv, **kwargs):
        if argv[0] != "herdr":
            raise AssertionError(argv)
        rc, out = raw(fake)(argv[1:])
        return subprocess.CompletedProcess(argv, rc, out, "")

    with mock.patch.object(subprocess, "run", side_effect=run), \
            mock.patch.object(hd.time, "sleep", side_effect=fake.sleep):
        hd.ensure_agent(drive_args(cwd="."))


def start_lead(fake):
    with tempfile.TemporaryDirectory() as box:
        lead.launch(7, "cfg.toml", "ws1", "/w_ws", "acct", coordinator="coord-main", herdr=fake, sleep=fake.sleep, box=box)


def dispatch_lead(fake):
    with tempfile.TemporaryDirectory() as box, mock.patch.object(hd.time, "sleep", side_effect=fake.sleep):
        coordinator.dispatch(7, raw(fake), cwd="/w_ws", box=box)


def raw(fake):
    def run(argv):
        argv = list(argv)
        if argv[:1] == ["--machine"]:
            argv = argv[2:]
        r = fake(*argv, check=False)
        if isinstance(r, dict) and "raw" in r:
            return 0, r["raw"]
        return (1, r["error"]) if isinstance(r, dict) and "error" in r else (0, json.dumps(r or {}))
    return run


def slot(created=True):
    return mock.patch.object(tl, "ensure_slot", return_value={"pane_id": "pL", "tab_id": "t", "created": created,
                                                              "warnings": []})


def launch(fake, created=True):
    with slot(created), tempfile.TemporaryDirectory() as box, \
            mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
        lead.launch(7, "cfg.toml", "ws1", "/w_ws", "acct", coordinator="coord-main", herdr=fake, sleep=fake.sleep, box=box)


def dispatch(fake, created=True):
    with slot(created), tempfile.TemporaryDirectory() as box, \
            mock.patch.object(hd.time, "sleep", side_effect=fake.sleep), \
            mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
        coordinator.dispatch(7, raw(fake), cwd="/w_ws", box=box)


class LaunchPaneBusyTest(unittest.TestCase):
    def test_new_pane_briefly_busy_still_launches(self):
        fake = BusyHerdr([BUSY, BUSY])
        launch(fake)
        self.assertEqual(fake.starts(), 3)

    def test_always_busy_is_bounded_and_reported_as_launch_failed(self):
        fake = BusyHerdr([BUSY] * 50)
        with self.assertRaises(RuntimeError) as cm:
            launch(fake)
        self.assertGreater(fake.starts(), 1)
        self.assertLessEqual(fake.starts(), hd.START_ATTEMPTS)
        self.assertEqual(hd.herdr_code(str(cm.exception)), BUSY)
        self.assertEqual(coordinator.classify_failure(str(cm.exception))[0], "launch_failed")

    def test_other_error_code_is_not_retried(self):
        fake = BusyHerdr([OTHER])
        with self.assertRaises(RuntimeError):
            launch(fake)
        self.assertEqual(fake.starts(), 1)

    def test_busy_on_reused_pane_is_not_retried(self):
        fake = BusyHerdr([BUSY])
        with self.assertRaises(RuntimeError):
            launch(fake, created=False)
        self.assertEqual(fake.starts(), 1)


class DispatchPaneBusyTest(unittest.TestCase):
    def test_new_pane_briefly_busy_still_dispatches(self):
        fake = BusyHerdr([BUSY])
        dispatch(fake)
        self.assertEqual(fake.starts(), 2)

    def test_always_busy_is_bounded_and_reported(self):
        fake = BusyHerdr([BUSY] * 50)
        with self.assertRaises(RuntimeError) as cm:
            dispatch(fake)
        self.assertLessEqual(fake.starts(), hd.START_ATTEMPTS)
        self.assertEqual(hd.herdr_code(str(cm.exception)), BUSY)

    def test_other_error_code_is_reported_at_once(self):
        fake = BusyHerdr([OTHER])
        with self.assertRaises(RuntimeError):
            dispatch(fake)
        self.assertEqual(fake.starts(), 1)


class DrivePaneBusyTest(unittest.TestCase):
    def test_exhausted_busy_error_lists_foreground_processes(self):
        class OccupiedPane(NewPaneHerdr):
            def __call__(self, *args, check=True):
                if args[:2] == ("pane", "process-info") and self.typed:
                    return {"result": {"process_info": {
                        "shell_pid": 10,
                        "foreground_processes": [
                            {"pid": 10, "name": "fish"},
                            {"pid": 11, "name": "log-writer"},
                            {"pid": 12, "name": "sync-helper"},
                        ],
                    }}}
                return super().__call__(*args, check=check)

        fake = OccupiedPane([BUSY] * 50)
        with self.assertRaises(RuntimeError) as cm:
            start_worker(fake)
        self.assertEqual(fake.starts(), hd.START_ATTEMPTS)
        message = str(cm.exception)
        self.assertEqual(hd.herdr_code(message), BUSY)
        for name in ("log-writer", "sync-helper"):
            self.assertIn(name, message)

    def test_new_split_pane_briefly_busy_still_starts(self):
        fake = BusyHerdr([BUSY, BUSY])
        run_ensure(fake)
        self.assertEqual(fake.starts(), 3)

    def test_new_tab_slot_briefly_busy_still_starts(self):
        fake = BusyHerdr([BUSY])
        with slot(True):
            run_ensure(fake, drive_args(tab="i7", split_in=None))
        self.assertEqual(fake.starts(), 2)

    def test_always_busy_is_bounded(self):
        fake = BusyHerdr([BUSY] * 50)
        with self.assertRaises(RuntimeError):
            run_ensure(fake)
        self.assertLessEqual(fake.starts(), hd.START_ATTEMPTS)

    def test_busy_on_given_pane_is_not_retried(self):
        fake = BusyHerdr([BUSY])
        with self.assertRaises(RuntimeError):
            run_ensure(fake, drive_args(use_pane="pU", split_in=None))
        self.assertEqual(fake.starts(), 1)

    def test_busy_on_reused_tab_slot_is_not_retried(self):
        fake = BusyHerdr([BUSY])
        with self.assertRaises(RuntimeError):
            with slot(False):
                run_ensure(fake, drive_args(tab="i7", split_in=None))
        self.assertEqual(fake.starts(), 1)


if __name__ == "__main__":
    unittest.main()
