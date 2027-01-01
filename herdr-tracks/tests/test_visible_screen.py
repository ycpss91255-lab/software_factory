import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import idle_pane
import coordinator as co  # noqa: E402
import herdr_drive as hd  # noqa: E402

OUTSIDE = ("Read file\n\n  Read(/etc/hostname)\n\nAllow this read outside the working directories?\n"
           "❯ 1. Yes, allow reading from this directory (always)\n  2. No, and don't ask again\n"
           "  3. No, ask again next time\n  4. Yes, but ask again next time\n")
BLANK = "\n   \n\n"


def _source(argv):
    return argv[argv.index("--source") + 1] if "--source" in argv else None


class DriveScreenTest(unittest.TestCase):
    def fake_run(self, visible, recent):
        calls = []

        def run(argv, **kw):
            calls.append(list(argv))
            src = _source(argv)
            return SimpleNamespace(returncode=0, stdout=visible if src == "visible" else recent)

        return run, calls

    def test_screen_prefers_visible(self):
        run, calls = self.fake_run(OUTSIDE, BLANK)
        with mock.patch.object(hd.subprocess, "run", side_effect=run):
            text = hd.screen("n")
        self.assertIn("outside the working directories", text)
        self.assertEqual(_source(calls[0]), "visible")

    def test_screen_falls_back_when_visible_blank(self):
        run, calls = self.fake_run(BLANK, OUTSIDE)
        with mock.patch.object(hd.subprocess, "run", side_effect=run):
            text = hd.screen("n")
        self.assertIn("outside the working directories", text)
        self.assertEqual([_source(c) for c in calls], ["visible", "recent-unwrapped"])

    def test_screen_classifies_outside_cwd_on_windows_like_output(self):
        run, _ = self.fake_run(OUTSIDE, BLANK)
        with mock.patch.object(hd.subprocess, "run", side_effect=run):
            c = hd.classify_block(hd.screen("n"))
        self.assertEqual(c["reason"], "outside_cwd")


class StartBlockedVisibleTest(unittest.TestCase):
    def run_main(self, visible, recent):
        d = _paths.tmpdir()
        task, schema = os.path.join(d, "t.md"), os.path.join(d, "s.json")
        open(task, "w").write("x")
        json.dump({"type": "object"}, open(schema, "w"))
        argv = ["x", "--name", "n", "--task-file", task, "--schema-file", schema,
                "--use-pane", "p", "--gh-user", "u", "--cwd", d, "--box", os.path.join(d, "box")]
        reads = []

        def fake_herdr(*a, **k):
            if a[:2] == ("pane", "process-info"):
                return idle_pane()
            if a[:2] == ("agent", "start"):
                raise RuntimeError("agent_not_ready: blocked during startup")
            if a[:2] == ("pane", "read"):
                src = a[a.index("--source") + 1] if "--source" in a else None
                reads.append(src)
                return {"raw": visible if src == "visible" else recent}
            return {}

        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            hd.main()
        return cm.exception.code, json.loads(out.getvalue()), reads

    def test_start_blocked_reads_visible_first(self):
        code, out, reads = self.run_main(OUTSIDE, BLANK)
        self.assertEqual(code, 3)
        self.assertEqual(out["reason"], "outside_cwd")
        self.assertEqual(reads[0], "visible")

    def test_start_blocked_falls_back_to_recent(self):
        _, out, reads = self.run_main(BLANK, OUTSIDE)
        self.assertEqual(out["reason"], "outside_cwd")
        self.assertEqual(reads, ["visible", "recent-unwrapped"])


class CoordinatorScreensTest(unittest.TestCase):
    def run_screens(self, visible, recent):
        calls = []

        def run(argv):
            calls.append(list(argv))
            if argv[:2] == ["agent", "list"]:
                return 0, json.dumps({"result": {"agents": [{"name": "i7-claude-lead", "pane_id": "p1"}]}})
            if argv[:2] == ["pane", "read"]:
                return 0, visible if _source(argv) == "visible" else recent
            return 0, ""

        return co.read_issue_screens(7, run), calls

    def test_prefers_visible(self):
        text, calls = self.run_screens(OUTSIDE, BLANK)
        self.assertIn("outside the working directories", text)
        reads = [c for c in calls if c[:2] == ["pane", "read"]]
        self.assertEqual(_source(reads[0]), "visible")

    def test_falls_back_when_visible_blank(self):
        text, calls = self.run_screens(BLANK, OUTSIDE)
        self.assertIn("outside the working directories", text)
        reads = [_source(c) for c in calls if c[:2] == ["pane", "read"]]
        self.assertEqual(reads, ["visible", "recent-unwrapped"])

    def test_never_sends_keys(self):
        _, calls = self.run_screens(OUTSIDE, BLANK)
        for c in calls:
            self.assertFalse(any("send" in str(x) for x in c[:2]), c)


if __name__ == "__main__":
    unittest.main()
