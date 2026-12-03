import contextlib
import io
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


def accept(argv, run):
    try:
        from accept import main
    except ModuleNotFoundError as exc:
        if exc.name != "accept":
            raise
        raise AssertionError("尚未實作驗收入口") from exc
    with contextlib.redirect_stdout(io.StringIO()) as output:
        status = main(argv, run=run)
    return status, output.getvalue()


class CheckoutTests(unittest.TestCase):
    def test_head_mismatch_stops_before_checks(self):
        resolve = ["git", "rev-parse", "--verify", "refs/heads/topic^{commit}"]
        checkout = ["git", "switch", "--detach", "a" * 40]
        head = ["git", "rev-parse", "--verify", "HEAD"]

        def run_command(cmd):
            outputs = {tuple(resolve): "a" * 40, tuple(checkout): "", tuple(head): "b" * 40}
            return subprocess.CompletedProcess(cmd, 0, outputs[tuple(cmd)])

        run = Mock(side_effect=run_command)
        status, output = accept(["--branch", "topic"], run)
        self.assertEqual(status, 1)
        self.assertIn("HEAD", output)
        self.assertEqual([call.args[0] for call in run.call_args_list], [resolve, checkout, head])


class ResultTests(unittest.TestCase):
    def test_summary_requires_every_check_to_pass(self):
        checks = {
            (sys.executable, "-I", "-m", "unittest", "discover", "-s", "herdr-tracks/tests"): (0, ""),
            (sys.executable, "-I", "-m", "unittest", "discover", "-s", "worktree-tools/tests"): (0, ""),
            (sys.executable, "-I", "-m", "unittest", "discover", "-s", "herdr-tracks/tests",
             "-p", "test_privacy.py"): (0, ""),
            (sys.executable, "-I", "herdr-tracks/tools/ghscan.py"): (0, ""),
            ("git", "log", "--format=%ae", "origin/agent..HEAD", "--"): (
                0, "123+example@users.noreply.github.com\n",
            ),
            ("git", "ls-files", "--", ":(glob)**/*.pyc"): (0, ""),
            ("git", "log", "--format=%B", "origin/agent..HEAD", "--"): (0, "驗收測試\n"),
        }
        checkout = {
            ("git", "rev-parse", "--verify", "refs/heads/topic^{commit}"): "a" * 40,
            ("git", "switch", "--detach", "a" * 40): "",
            ("git", "rev-parse", "--verify", "HEAD"): "a" * 40,
            ("git", "status", "--porcelain"): "",
        }
        bad_outputs = {
            ("git", "log", "--format=%ae", "origin/agent..HEAD", "--"): (
                0, "example@" + "example.com\n",
            ),
            ("git", "ls-files", "--", ":(glob)**/*.pyc"): (0, "cache.pyc\n"),
            ("git", "log", "--format=%B", "origin/agent..HEAD", "--"): (
                0, "/ho" + "me/example/project\n",
            ),
        }
        for failing in (None, *checks):
            with self.subTest(failing=failing):
                outcomes = {cmd: (0, value) for cmd, value in checkout.items()}
                outcomes.update(checks)
                if failing is not None:
                    outcomes[failing] = bad_outputs.get(failing, (1, ""))

                def run_command(cmd):
                    code, output = outcomes[tuple(cmd)]
                    return subprocess.CompletedProcess(cmd, code, output)

                run = Mock(side_effect=run_command)
                status, output = accept(["--branch", "topic"], run)
                self.assertEqual(status, int(failing is not None))
                self.assertIn("驗收通過" if failing is None else "驗收不通過", output)
                self.assertEqual({tuple(call.args[0]) for call in run.call_args_list}, set(outcomes))
