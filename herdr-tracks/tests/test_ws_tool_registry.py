import io
import os
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, init


class Terminal(io.StringIO):
    def readline(self, *args):
        line = super().readline(*args)
        if not line:
            raise AssertionError("非預期的終端機詢問")
        return line

    def isatty(self):
        return True


class RegistryCase(WsCase):
    script = "tools/remote_test.sh"
    runner = "tools/queue_runner.py"

    def setUp(self):
        super().setUp()
        self.root = Path(self.ws)
        (self.root / "tools").mkdir()
        (self.root / self.script).write_text("echo ok\n")
        (self.root / self.runner).write_text("print('ok')\n")
        self.install()

    def install(self):
        init.run(self.ws, home=self.home, only=["ws-harness"], dry_run=False, consent=True)

    def cli(self, *args, agent=False, tty=True, success=True, answers="y\n"):
        stream = Terminal if tty else io.StringIO
        output = stream()
        with patch.dict(os.environ, HERDR_TRACKS_AGENT=str(int(agent))), \
                patch("sys.stdin", stream(answers)), patch("sys.stdout", output), patch("sys.stderr", output):
            try:
                code = init.main(["--ws", self.ws, "--home", self.home, *args])
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code == 0, success, output.getvalue())
        self.assertNotIn("unrecognized arguments", output.getvalue())
        return output.getvalue()

    def register(self, path=script, program="bash", role="lead", **kwargs):
        return self.cli("--register-tool", path, "--interpreter", program, "--role", role, **kwargs)

    def listing(self):
        return self.cli("--list-tools")


class RegistryManagement(RegistryCase):
    def test_terminal_manages_workspace_tools(self):
        self.cli("--only", "ws-harness", answers="")
        self.assertNotIn(self.script, self.listing())
        self.register()
        self.assertIn(self.script, self.listing())
        self.cli("--remove-tool", self.script)
        self.assertNotIn(self.script, self.listing())

    def test_only_human_terminal_can_change_registry(self):
        for mode in (dict(agent=True), dict(tty=False)):
            with self.subTest(mode=mode):
                self.register(success=False, **mode)
                self.assertNotIn(self.script, self.listing())
                self.register()
                self.cli("--remove-tool", self.script, success=False, **mode)
                self.assertIn(self.script, self.listing())
                self.cli("--remove-tool", self.script)

    def test_outside_workspace_is_rejected(self):
        outside = Path(self.tmp) / "outside.sh"
        outside.write_text("echo ok\n")
        (self.root / "tools/link.sh").symlink_to(outside)
        self.register("../outside.sh", success=False)
        self.register("tools/link.sh", success=False)
        self.assertNotIn("outside.sh", self.listing())
        self.assertNotIn("link.sh", self.listing())
