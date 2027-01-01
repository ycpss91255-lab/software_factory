import re
import subprocess
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import coordinator  # noqa: E402
import herdr_drive as hd  # noqa: E402
from test_shell_ready import SlowShellHerdr, drive_args, run_ensure  # noqa: E402
from test_start_pane_busy import BUSY, dispatch, herdr_body, launch, raw, slot  # noqa: E402

QUIETS = re.compile(r"function fish_prompt;")
ZOMBIE = {"result": {"process_info": {"shell_pid": 1, "foreground_processes": [{"pid": 1, "name": "fish"},
                                                                                  {"pid": 2, "name": "fish"}]}}}


class TideHerdr(SlowShellHerdr):
    def __init__(self):
        super().__init__(ready_at=0.0)
        self.quiet = set()

    def __call__(self, *args, check=True):
        if args[:2] == ("pane", "run") and QUIETS.search(args[3]):
            self.quiet.add(args[2])
        if args[:2] == ("pane", "process-info"):
            self.calls.append((self.now, args))
            return ZOMBIE
        if args[:2] == ("agent", "start"):
            pane = args[args.index("--pane") + 1]
            if pane not in self.quiet:
                self.calls.append((self.now, args))
                body = herdr_body(BUSY, pane)
                if check:
                    raise RuntimeError(f"herdr {' '.join(args)} 失敗：{body}")
                return {"error": body}
        return super().__call__(*args, check=check)

    def starts(self):
        return len(self.times("agent", "start"))


class TidePromptWorkerTest(unittest.TestCase):
    def assert_first_start(self, fake):
        self.assertEqual(fake.starts(), 1, fake.calls)
        self.assertEqual(len(fake.typed), 1, fake.typed)

    def test_new_split_pane_starts_without_settle(self):
        fake = TideHerdr()
        run_ensure(fake)
        self.assert_first_start(fake)

    def test_given_pane_starts_without_settle(self):
        fake = TideHerdr()
        run_ensure(fake, drive_args(use_pane="pU", split_in=None))
        self.assert_first_start(fake)

    def test_reused_tab_slot_starts_without_settle(self):
        fake = TideHerdr()
        with slot(False):
            run_ensure(fake, drive_args(tab="i7", split_in=None))
        self.assert_first_start(fake)

    def test_lead_launch_new_and_reused_start_without_settle(self):
        for created in (True, False):
            fake = TideHerdr()
            launch(fake, created=created)
            self.assert_first_start(fake)

    def test_dispatch_new_and_reused_start_without_settle(self):
        for created in (True, False):
            fake = TideHerdr()
            dispatch(fake, created=created)
            self.assert_first_start(fake)

    def test_remote_init_lines_do_not_touch_prompt(self):
        worker, remote_lead = SlowShellHerdr(ready_at=0.0), SlowShellHerdr(ready_at=0.0)
        run_ensure(worker, machine="m1")
        with slot(True), tempfile.TemporaryDirectory() as box, \
                mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
            coordinator.dispatch(7, raw(remote_lead), cwd="/w_ws", machine="m1", box=box)
        typed = worker.typed + remote_lead.typed
        self.assertEqual(len(typed), 2, typed)
        for _, line in typed:
            self.assertNotIn("fish_prompt", line)
        self.assertNotIn("fish_prompt", hd.pane_init_cmd("u", "C:/w", remote=True))

    def test_local_dispatch_line_is_silent_no_op_outside_fish(self):
        fake = TideHerdr()
        dispatch(fake)
        line = fake.typed[0][1]
        marker = SlowShellHerdr.printed(line)
        p = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=30)
        self.assertEqual((p.stdout, p.stderr), (marker + "\n", ""))


if __name__ == "__main__":
    unittest.main()
