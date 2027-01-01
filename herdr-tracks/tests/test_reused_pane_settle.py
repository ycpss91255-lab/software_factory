import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import coordinator  # noqa: E402
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402
import team_layout as tl  # noqa: E402
from test_shell_ready import drive_args, run_ensure  # noqa: E402
from test_shell_settle import ZombieShellHerdr, settle_lines  # noqa: E402
from test_start_pane_busy import raw  # noqa: E402

SHELL_PID = 4100


class ReusedZombieHerdr(ZombieShellHerdr):
    def __init__(self, foreground=("fish", "fish"), settle_prints=True, shell_in_front=True):
        super().__init__(settle_prints=settle_prints)
        self.foreground, self.first_pid = foreground, SHELL_PID if shell_in_front else SHELL_PID + 1

    def __call__(self, *args, check=True):
        if args[:2] == ("pane", "process-info"):
            self.calls.append((self.now, args))
            names, first = (self.foreground, self.first_pid) if self.zombie else (("fish",), SHELL_PID)
            procs = [{"name": n, "pid": first + i, "cwd": "/w"} for i, n in enumerate(names)]
            return {"id": "cli:pane:process_info", "type": "pane_process_info",
                    "result": {"process_info": {"pane_id": args[args.index("--pane") + 1], "shell_pid": SHELL_PID,
                                                "foreground_process_group_id": SHELL_PID,
                                                "foreground_processes": procs}}}
        return super().__call__(*args, check=check)


def reused():
    return mock.patch.object(tl, "ensure_slot", return_value={"pane_id": "pL", "tab_id": "t", "created": False,
                                                              "warnings": []})


def launch(fake):
    with reused(), tempfile.TemporaryDirectory() as box, \
            mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
        lead.launch(7, "cfg.toml", "ws1", "/w_ws", "acct", coordinator="coord-main", herdr=fake, sleep=fake.sleep, box=box)


def dispatch(fake, machine=None):
    with reused(), tempfile.TemporaryDirectory() as box, \
            mock.patch.object(hd.time, "sleep", side_effect=fake.sleep), \
            mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
        coordinator.dispatch(7, raw(fake), cwd="/w_ws", machine=machine, box=box)


def ensure_reused_slot(fake, machine=None):
    with reused():
        run_ensure(fake, drive_args(tab="i7", split_in=None), machine=machine)


def ensure_given_pane(fake, machine=None):
    run_ensure(fake, drive_args(use_pane="pL", split_in=None), machine=machine)


PATHS = {"launch": lambda f, m=None: launch(f), "dispatch": dispatch, "ensure_slot": ensure_reused_slot,
         "use_pane": ensure_given_pane}


class ReusedPaneSettleTest(unittest.TestCase):
    def test_reused_pane_with_shell_zombie_is_settled_then_started(self):
        for path, go in PATHS.items():
            for machine in (None, "m1"):
                fake = ReusedZombieHerdr()
                go(fake, machine)
                self.assertEqual(fake.starts(), 2, (path, machine))
                self.assertEqual(len(settle_lines(fake)), 1, (path, machine))

    def test_reused_pane_running_another_program_is_left_alone(self):
        for path, go in PATHS.items():
            fake = ReusedZombieHerdr(foreground=("fish", "codex"))
            with self.assertRaises(RuntimeError):
                go(fake)
            self.assertEqual(fake.starts(), 1, path)
            self.assertEqual(settle_lines(fake), [], path)

    def test_foreground_without_the_shell_is_left_alone(self):
        fake = ReusedZombieHerdr(foreground=("vim", "vim"), shell_in_front=False)
        with self.assertRaises(RuntimeError):
            launch(fake)
        self.assertEqual(fake.starts(), 1)
        self.assertEqual(settle_lines(fake), [])

    def test_reused_pane_settle_failure_does_not_close_pane(self):
        for path, go in PATHS.items():
            fake = ReusedZombieHerdr(settle_prints=False)
            with self.assertRaises(hd.ShellNotReady):
                go(fake)
            self.assertFalse([a for _, a in fake.calls if a[:2] == ("pane", "close")], (path, fake.calls))


if __name__ == "__main__":
    unittest.main()
