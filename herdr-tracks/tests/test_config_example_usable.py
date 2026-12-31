import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import coordinator  # noqa: E402
import lead_run  # noqa: E402
from init_helpers import complete_marker, fake_gh_login, topic_record  # noqa: E402

EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "config.example.toml")
PLACEHOLDER = re.compile(r"^example-[a-z0-9-]+$")


def setUpModule():
    fake_gh_login()


def example_text():
    with open(EXAMPLE, encoding="utf-8") as f:
        return f.read()


class ExampleUsableTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(os.path.join(self.ws, "src"))
        complete_marker(self.ws)
        topic_record(self.ws)

    def test_lead_run_dry_run_accepts_the_example_verbatim(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lead_run.main(["--config", EXAMPLE, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                                "--cwd", os.path.join(self.ws, "src"), "--base", "agent", "--dry-run"])
        self.assertEqual(rc, 0, out.getvalue())

    def test_coordinator_dispatch_accepts_the_example_verbatim(self):
        launcher = mock.Mock(return_value="i7-claude-lead")
        out, err = io.StringIO(), io.StringIO()
        argv = ["dispatch", "--config", EXAMPLE, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                "--cwd", os.path.join(self.ws, "src"), "--state", os.path.join(self.tmp, "s.json")]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = coordinator.main(argv, run=lambda argv: (0, '{"result": {"agents": []}}'), launcher=launcher, now=100)
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        launcher.assert_called_once()


class ExampleContentTest(unittest.TestCase):
    def setUp(self):
        self.cfg = tomllib.loads(example_text())

    def test_remote_machine_is_commented_out(self):
        self.assertNotIn("machine", self.cfg)
        self.assertRegex(example_text(), r"(?m)^# \[machine\]$")

    def test_accounts_are_distinct_placeholders(self):
        accounts = self.cfg["forge"]["accounts"]
        for role, name in accounts.items():
            with self.subTest(role=role):
                self.assertRegex(name, PLACEHOLDER)
        self.assertEqual(len(set(accounts.values())), len(accounts))


if __name__ == "__main__":
    unittest.main()
