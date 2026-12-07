import json
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import coordinator  # noqa: E402
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402
import team_layout as tl  # noqa: E402
from test_shell_ready import SlowShellHerdr, run_ensure  # noqa: E402
from test_start_pane_busy import BUSY, herdr_body, raw  # noqa: E402


class ZombieShellHerdr(SlowShellHerdr):
    def __init__(self, settle_prints=True):
        super().__init__(ready_at=0.0)
        self.zombie = False
        self.settle_prints = settle_prints

    def __call__(self, *args, check=True):
        if args[:2] == ("pane", "run"):
            self.zombie = not self.typed
            if not self.settle_prints and self.typed:
                self.calls.append((self.now, args))
                self.typed.append((self.now, "noop"))
                return {}
        if args[:2] == ("agent", "start") and self.zombie:
            self.calls.append((self.now, args))
            body = herdr_body(BUSY, args[args.index("--pane") + 1])
            if check:
                raise RuntimeError(f"herdr {' '.join(args)} 失敗：{body}")
            return {"error": body}
        return super().__call__(*args, check=check)

    def starts(self):
        return len(self.times("agent", "start"))


def slot():
    return mock.patch.object(tl, "ensure_slot", return_value={"pane_id": "pL", "tab_id": "t", "created": True,
                                                              "warnings": []})


def launch(fake):
    with slot(), tempfile.TemporaryDirectory() as box, \
            mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
        lead.launch(7, "cfg.toml", "ws1", "/w/src", "acct", coordinator="coord-main", herdr=fake, sleep=fake.sleep, box=box)


def dispatch(fake, machine=None):
    with slot(), tempfile.TemporaryDirectory() as box, \
            mock.patch.object(hd.time, "sleep", side_effect=fake.sleep), \
            mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
        coordinator.dispatch(7, raw(fake), cwd="/w/src", machine=machine, box=box)


def settle_lines(fake):
    return [cmd for _, cmd in fake.typed[1:]]


class ShellSettleTest(unittest.TestCase):
    def test_launch_nudges_shell_then_starts_when_init_line_leaves_zombie(self):
        fake = ZombieShellHerdr()
        launch(fake)
        self.assertEqual(fake.starts(), 2)
        self.assertEqual(len(settle_lines(fake)), 1)

    def test_ensure_agent_nudges_shell_then_starts_local_and_remote(self):
        for machine in (None, "m1"):
            fake = ZombieShellHerdr()
            run_ensure(fake, machine=machine)
            self.assertEqual(fake.starts(), 2, machine)
            self.assertEqual(len(settle_lines(fake)), 1, machine)

    def test_dispatch_nudges_shell_then_starts_local_and_remote(self):
        for machine in (None, "win"):
            fake = ZombieShellHerdr()
            dispatch(fake, machine)
            self.assertEqual(fake.starts(), 2, machine)
            self.assertEqual(len(settle_lines(fake)), 1, machine)

    def test_settle_marker_never_appears_closes_pane_and_stops(self):
        fake = ZombieShellHerdr(settle_prints=False)
        with self.assertRaises(hd.ShellNotReady):
            launch(fake)
        self.assertEqual(fake.starts(), 1)
        self.assertTrue([a for _, a in fake.calls if a[:3] == ("pane", "close", "pL")], fake.calls)

    def test_settle_line_is_builtin_marker_only(self):
        fake = ZombieShellHerdr()
        launch(fake)
        first, settle = fake.typed[0][1], settle_lines(fake)[0]
        self.assertNotIn("$(", settle)
        self.assertNotIn("gh ", settle)
        self.assertTrue(SlowShellHerdr.printed(settle).startswith(hd.READY_PREFIX))
        self.assertNotEqual(SlowShellHerdr.printed(first), SlowShellHerdr.printed(settle))

    def test_existing_pane_busy_is_not_nudged(self):
        fake = ZombieShellHerdr()
        with mock.patch.object(tl, "ensure_slot", return_value={"pane_id": "pL", "tab_id": "t", "created": False,
                                                                "warnings": []}), \
                tempfile.TemporaryDirectory() as box, \
                mock.patch.object(hd, "prompt_agent", return_value={"result": {}}), \
                self.assertRaises(RuntimeError):
            lead.launch(7, "cfg.toml", "ws1", "/w/src", "acct", coordinator="coord-main", herdr=fake, sleep=fake.sleep,
                        box=box)
        self.assertEqual(fake.starts(), 1)
        self.assertEqual(settle_lines(fake), [])


if __name__ == "__main__":
    unittest.main()
