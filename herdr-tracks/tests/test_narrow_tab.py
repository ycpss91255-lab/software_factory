import fcntl
import json
import os
from pathlib import Path
import signal
import sys
import time
import unittest
from unittest import mock

import _paths
import coordinator
from fake_herdr import FakeHerdr
from idle_screens import COMPOSER
import lead_run
from test_lead_run import make
from test_round_restart_runner import LayoutDrive, RecIO

CLIENT = """#!{python} -I
import fcntl
import json
import os
from pathlib import Path
import select
import struct
import sys
import termios
import tty

if sys.argv[1:2] not in ([], ["session"], ["--session"]) or not os.isatty(0):
    sys.exit(2)
home = Path(os.environ["HOME"])
state = Path(os.environ.get("XDG_STATE_HOME") or home / ".local/state") / "herdr/client"
config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
selected = state / "endpoint-selection.json"
local = config.resolve() == Path({config!r}) and not selected.exists()
state.mkdir(parents=True, exist_ok=True)
(state / "last-run").write_text(str(os.getpid()))
record = Path({records!r}, str(os.getpid()))
lock = open(str(record) + ".lock", "w")
fcntl.flock(lock, fcntl.LOCK_EX)
tty.setraw(0)
typed = 0
while True:
    rows, cols = struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, bytes(8)))[:2]
    part = Path(str(record) + ".part")
    part.write_text(json.dumps(dict(pid=os.getpid(), size=[cols, rows], local=local, typed=typed)))
    part.replace(str(record) + ".json")
    if select.select([0], [], [], 0.02)[0]:
        try:
            data = os.read(0, 1024)
        except OSError:
            break
        if not data:
            break
        typed += len(data)
"""


class Interrupted(BaseException):
    pass


class LocalHerdr(FakeHerdr):
    def __init__(self, records):
        self.records, self.clients = records, []
        super().__init__()

    def connections(self):
        live = []
        for path in sorted(self.records.glob("*.json")):
            with open(path.with_suffix(".lock"), encoding="utf-8") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    live.append(json.loads(path.read_text(encoding="utf-8")))
        return live

    def size(self):
        if self.clients:
            return self.clients[0]
        return next((tuple(c["size"]) for c in self.connections() if c["local"]), (120, 40))

    w = property(lambda self: self.size()[0], lambda self, value: None)
    h = property(lambda self: self.size()[1], lambda self, value: None)

    def __call__(self, argv):
        if argv[:2] == ["agent", "start"]:
            self.calls.append(list(argv))
            self.add_agent(argv[2], argv[argv.index("--pane") + 1])
            return 0, "{}"
        if argv[:2] == ["agent", "read"]:
            return 0, COMPOSER["claude"]
        if argv[:2] == ["agent", "prompt"]:
            return 0, "{}"
        return super().__call__(argv)


class WorkerDrive(LayoutDrive):
    working = None

    def __call__(self, argv):
        try:
            result = super().__call__(argv)
        except Exception as exc:
            if "欄寬不足" not in str(exc) and "每欄最多" not in str(exc):
                raise
            return 4, json.dumps({"status": "failed", "error": str(exc)})
        if argv[argv.index("--name") + 1] == self.working:
            return 5, json.dumps({"status": "running", "agent_status": "working"})
        return result


class NarrowTabTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.box = os.path.join(self.tmp, "box")
        root = Path(self.tmp).resolve()
        self.home, records, tools = root / "home", root / "records", root / "bin"
        for folder in (self.home / ".config/herdr", self.home / ".local/state/herdr/client", records, tools):
            folder.mkdir(parents=True)
        (self.home / ".config/herdr/config.toml").write_text("[server]\n", encoding="utf-8")
        (self.home / ".local/state/herdr/client/endpoint-selection.json").write_text('"remote"', encoding="utf-8")
        client = tools / "herdr"
        client.write_text(CLIENT.format(python=sys.executable, config=str(self.home / ".config"), records=str(records)),
                          encoding="utf-8")
        client.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k not in ("XDG_STATE_HOME", "XDG_CONFIG_HOME")}
        env.update(HOME=str(self.home), PATH=f"{tools}{os.pathsep}{env.get('PATH', '')}")
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.local = LocalHerdr(records)
        self.addCleanup(self.stop_connections)
        self.io = RecIO()
        self.drive = WorkerDrive(self.local, self.box)
        self.runner = self.new_runner()

    def new_runner(self):
        return make(self.tmp, drive=self.drive, io=self.io, herdr_run=self.local)[0]

    def stop_connections(self):
        for connection in self.local.connections():
            os.kill(connection["pid"], signal.SIGKILL)

    def dispatch(self, issue=7):
        coordinator.dispatch(issue, self.local, cwd="/w_ws", workspace="w1", box=self.box)

    def assert_disconnected(self):
        deadline = time.monotonic() + 5
        while self.local.connections() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.local.connections(), [])

    def resize_after_builder(self, size):
        def resize(name):
            if name == "i7-codex-builder":
                self.local.clients = [size]

        self.local.clients = [(203, 60)]
        self.drive.after_start = resize

    def resume(self, runner):
        if "i7-codex-builder" in self.drive.started:
            runner.ctx.update(pr=12, built=True, round=runner.fix_rounds())

    def verify_waiting(self, runner, action):
        waits = 0
        sleep = time.sleep

        def wait(seconds=0):
            nonlocal waits
            waits += 1
            if waits == 3:
                action()
            if waits > 50:
                raise Interrupted
            sleep(0.01)

        with mock.patch("time.sleep", wait):
            while True:
                try:
                    return runner.verify(7)
                except lead_run.Waiting as exc:
                    self.assertEqual(exc.reason, "running")
                    wait()
                    self.resume(runner)

    def restore_window(self):
        self.local.clients = [(203, 60)]

    def size_reports(self, needed):
        return [body for body in self.io.posted if needed in body]

    def hold_spec_review(self):
        self.drive.working = "i7-claude-review-spec"

    def finish_spec_review(self):
        self.drive.working = None

    def test_unattended_dispatch_supports_both_reviewers(self):
        self.hold_spec_review()
        self.drive.after_start = lambda name: name == "i7-claude-review-standards" and self.finish_spec_review()
        self.dispatch()
        result = self.verify_waiting(self.runner, lambda: None)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertIn("i7-claude-review-spec", self.drive.started)
        self.assertIn("i7-claude-review-standards", self.drive.started)

    def test_narrow_window_reports_once_and_resumes_review(self):
        self.resize_after_builder((110, 60))
        self.dispatch()
        result = self.verify_waiting(self.runner, self.restore_window)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(self.drive.started.count("i7-codex-builder"), 1)
        self.assertEqual(len(self.size_reports("124")), 1, self.io.posted)
        self.assertEqual(list(self.local.records.iterdir()), [])

    def test_last_team_releases_background(self):
        self.dispatch()
        self.dispatch(8)
        self.runner.verify(7)
        self.assertEqual(len(self.local.connections()), 1)
        self.assertEqual(coordinator.close_verified(7, self.local, box=self.box)["residual"], [])
        self.assertEqual(len(self.local.connections()), 1)
        self.assertEqual(coordinator.close_verified(8, self.local, box=self.box)["residual"], [])
        self.assert_disconnected()

    def test_reconnected_window_controls_layout(self):
        self.dispatch()
        self.runner.verify(7)
        self.assertEqual(len(self.local.connections()), 1)
        self.restore_window()
        self.runner.fix(7, "1. [major] x.py: 壞了 → 修")
        result = self.runner.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assert_disconnected()
        self.assertEqual(self.local.size(), (203, 60))

    def user_files(self):
        return {str(p.relative_to(self.home)): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

    def test_background_leaves_user_state_and_input_untouched(self):
        before = self.user_files()
        self.dispatch()
        self.runner.verify(7)
        self.assertEqual([(c["local"], c["typed"]) for c in self.local.connections()], [(True, 0)])
        self.assertEqual(self.user_files(), before)
        self.assertEqual(self.local.texts, [])
        touched = [c for c in self.local.calls if c[1:2] in (["focus"], ["send-keys"], ["send-text"])
                   or c[0] in ("machine", "config", "server") and c[1:2] not in (["list"], ["status"])]
        self.assertEqual(touched, [])

    def test_short_window_reports_once_and_resumes_review(self):
        self.resize_after_builder((203, 40))
        self.hold_spec_review()
        self.dispatch()

        def restore():
            self.restore_window()
            self.finish_spec_review()

        result = self.verify_waiting(self.runner, restore)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(self.drive.started.count("i7-claude-review-spec"), 1)
        self.assertEqual(self.drive.started.count("i7-claude-review-standards"), 1)
        self.assertEqual(len(self.size_reports("48")), 1, self.io.posted)
        self.assertEqual(list(self.local.records.iterdir()), [])

    def test_partial_resize_keeps_one_report_until_both_reviewers_start(self):
        self.resize_after_builder((110, 40))
        self.hold_spec_review()
        self.dispatch()

        def widen():
            self.local.clients = [(203, 40)]
            raise Interrupted

        with self.assertRaises(Interrupted):
            self.verify_waiting(self.runner, widen)
        self.assertEqual(len(self.size_reports("視窗太小")), 1)
        self.resume(self.runner)

        def restore():
            self.assertIn("i7-claude-review-spec", self.drive.started)
            self.assertNotIn("i7-claude-review-standards", self.drive.started)
            self.restore_window()
            self.finish_spec_review()

        result = self.verify_waiting(self.runner, restore)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertIn("i7-claude-review-standards", self.drive.started)
        self.assertEqual(len(self.size_reports("視窗太小")), 1)

    def test_four_fixed_right_slots_at_54_rows_report_capacity_without_waiting(self):
        self.local.clients = [(240, 54)]
        self.dispatch()
        for role in ("researcher", "tester", "reviewer-final"):
            slot = lead_run.team_layout.ensure_slot("i7", role, self.box, research=True, run=self.local)
            self.local.add_agent(f"i7-claude-{role}", slot["pane_id"])

        try:
            with mock.patch("time.sleep", return_value=None):
                result = self.runner.verify(7)
        except lead_run.Waiting as exc:
            self.fail(f"容量不足時不應等待視窗：{exc}")
        self.assertEqual(len(self.drive.tasks["i7-codex-builder"]), 2)
        self.assertEqual(self.size_reports("視窗太小"), [])
        self.assertIn("每欄最多 3 個", str(result))

    def test_restarted_lead_does_not_repeat_size_report(self):
        def interrupt():
            raise Interrupted

        self.resize_after_builder((110, 60))
        self.dispatch()
        try:
            self.verify_waiting(self.runner, interrupt)
        except Interrupted:
            pass
        self.assertEqual(len(self.size_reports("124")), 1, self.io.posted)
        restarted = self.new_runner()
        self.resume(restarted)
        result = self.verify_waiting(restarted, self.restore_window)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(self.size_reports("124")), 1, self.io.posted)
