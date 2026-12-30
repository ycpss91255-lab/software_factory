import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import _paths  # noqa: F401
import coordinator
import lead_io
import session_message
import test_session_message


class PublicWordsCli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "settings.toml"
        self.config.write_text(test_session_message.BASE_CFG % '[coordinator]\nname="main"\n'
                               + '[privacy]\nblocked_words = ["unused", "LabHost7"]\n', encoding="utf-8")
        self.sent = []

    def gh(self, cmd, env=None, stdin=None):
        if cmd[1:3] == ["issue", "view"]:
            return 0, '{"body":"","comments":[],"labels":[]}'
        if cmd[1:3] in (["issue", "comment"], ["pr", "comment"]):
            self.sent.append(stdin)
            return 0, test_session_message.CMT
        return 0, "lead-acct"

    def run_cli(self, main, args):
        with patch.object(lead_io, "_default_run", side_effect=self.gh), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            main(args)
        return out.getvalue() + err.getvalue()

    def assert_guarded(self, main, args):
        self.run_cli(main, [*args, "公開內容"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("公開內容", self.sent.pop())
        log = self.run_cli(main, [*args, "包含 labHOST7"])
        self.assertEqual(self.sent, [])
        self.assertIn("blocked_words[1]", log)

    def test_session_message(self):
        self.assert_guarded(session_message.main, [
            "--config", str(self.config), "--issue", "7", "--type", "needs-info", "--to", "main", "--text"])

    def test_coordinator_decision(self):
        for target in ("--issue", "--pr"):
            with self.subTest(target=target):
                self.sent.clear()
                self.assert_guarded(coordinator.main, [
                    "decide", "--config", str(self.config), target, "7", "--kind", "approve", "--basis", "#7"])
