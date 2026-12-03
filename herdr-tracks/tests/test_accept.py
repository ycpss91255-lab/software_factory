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
