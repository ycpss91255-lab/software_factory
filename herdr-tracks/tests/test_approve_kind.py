import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401
import approvals  # noqa: E402
import lead_run  # noqa: E402
import test_lead_run  # noqa: E402

SCREEN = "  Would you like to run the following command?\n\n  $ python3 -m unittest\n\n› 1. Yes, proceed (y)\n"


def approvals_accepts_kind(kind):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            approvals.main(["handle", "--agent", "a", "--kind", kind, "--role", "tester", "--help"])
        except SystemExit as e:
            return e.code == 0
    return False


class ApproveKindTest(unittest.TestCase):
    def test_handle_accepts_agy(self):
        self.assertTrue(approvals_accepts_kind("agy"))

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.assertIsNotNone(approvals.parse_prompt(SCREEN))

    def step(self, kind):
        r, drive, _ = test_lead_run.make(self.tmp)
        drive.on("review", (3, {"status": "blocked", "reason": "approval_prompt", "hint": "h", "screen": SCREEN}))
        r._step(r.reviewer_name("spec"), kind, "rev", "review", "t", lead_run.FIND_SCHEMA)

    def test_kind_approvals_rejects_escalates_instead_of_approve_cmd(self):
        self.assertFalse(approvals_accepts_kind("unknown"))
        with self.assertRaises(lead_run.WorkerNeedsHuman) as cm:
            self.step("unknown")
        self.assertIn("unknown", str(cm.exception))
        self.assertIn("approvals", str(cm.exception))

    def test_supported_kinds_get_an_approve_cmd_approvals_accepts(self):
        for kind in ("claude", "codex"):
            with self.subTest(kind=kind):
                with self.assertRaises(lead_run.Waiting) as cm:
                    self.step(kind)
                self.assertIn(f"--kind {kind}", cm.exception.approve_cmd)
                self.assertTrue(approvals_accepts_kind(kind))


if __name__ == "__main__":
    unittest.main()
