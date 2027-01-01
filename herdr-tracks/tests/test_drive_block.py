import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import idle_pane
import herdr_drive as hd  # noqa: E402
from test_drive_login_screen import COMPOSER  # noqa: E402

TRUST = "Quick safety check: Is this a project you created or one you trust?\n  1. Yes, I trust this folder\n  2. No, exit"
LOGIN = (" Select login method:\n\n ❯ 1. Claude account with subscription · Individual, Team, or Enterprise\n"
         "   2. Anthropic Console account · API usage billing\n"
         "   3. 3rd-party platform · Bedrock, Microsoft Foundry, Google Vertex AI")
OUTSIDE = ("Read file\n\n  Read(/etc/hostname)\n\nAllow this read outside the working directories?\n"
           "❯ 1. Yes, allow reading from this directory (always)\n  2. No, and don't ask again\n"
           "  3. No, ask again next time\n  4. Yes, but ask again next time")


class ClassifyTest(unittest.TestCase):
    def test_trust_prompt(self):
        r = hd.classify_block(TRUST)
        self.assertEqual(r["reason"], "trust_folder")
        self.assertTrue(r["hint"])

    def test_login_prompt(self):
        self.assertEqual(hd.classify_block(LOGIN)["reason"], "login_required")

    def test_outside_cwd_prompt(self):
        self.assertEqual(hd.classify_block(OUTSIDE)["reason"], "outside_cwd")

    def test_unknown(self):
        r = hd.classify_block("something else entirely")
        self.assertEqual(r["reason"], "unknown")
        self.assertTrue(r["hint"])

    def test_empty_is_unknown(self):
        self.assertEqual(hd.classify_block("")["reason"], "unknown")
        self.assertEqual(hd.classify_block(None)["reason"], "unknown")

    def test_redacts_tokens(self):
        s = hd.redact("token ghp_" + "a" * 36 + " and github_pat_" + "b" * 30)
        self.assertNotIn("ghp_" + "a" * 36, s)
        self.assertNotIn("github_pat_", s)

    def test_redacts_home_paths_and_keeps_the_rest(self):
        tok = "ghp_" + "a" * 36
        s = hd.redact("讀不到 /ho" + "me/alice/proj/x.py 與 C:\\Us" + "ers\\alice\\y；token " + tok + "；原因保留")
        self.assertNotIn("/ho" + "me/alice", s)
        self.assertNotIn("alice", s)
        self.assertNotIn(tok, s)
        self.assertIn("讀不到 ~/proj/x.py 與 ~\\y；token <REDACTED>；原因保留", s)


class StartBlockedTest(unittest.TestCase):
    def run_main(self, pane_text, start_error="herdr agent start n 失敗：agent_not_ready: blocked during startup"):
        d = _paths.tmpdir()
        task, schema = os.path.join(d, "t.md"), os.path.join(d, "s.json")
        open(task, "w").write("x")
        json.dump({"type": "object"}, open(schema, "w"))
        argv = ["x", "--name", "n", "--task-file", task, "--schema-file", schema,
                "--use-pane", "p", "--gh-user", "u", "--cwd", d, "--box", os.path.join(d, "box")]
        calls = []

        def fake_herdr(*a, **k):
            calls.append(a)
            if a[:2] == ("pane", "process-info"):
                return idle_pane()
            if a[:2] == ("agent", "start"):
                raise RuntimeError(start_error)
            if a[:2] == ("pane", "read"):
                return {"raw": pane_text}
            return {}

        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            hd.main()
        return cm.exception.code, json.loads(out.getvalue()), calls

    def test_start_not_ready_reports_blocked_with_reason(self):
        code, out, _ = self.run_main(TRUST)
        self.assertEqual(code, 3)
        self.assertEqual(out["status"], "blocked")
        self.assertEqual(out["reason"], "trust_folder")
        self.assertTrue(out["hint"])
        self.assertIn("trust this folder", out["screen"])

    def test_never_sends_keys(self):
        _, _, calls = self.run_main(TRUST)
        for c in calls:
            self.assertNotIn(c[:2], [("pane", "send-keys"), ("agent", "send")])
            self.assertFalse(any("send" in str(x) for x in c[:2]), c)

    def test_other_start_error_is_failed_not_blocked(self):
        code, out, calls = self.run_main(TRUST, start_error="herdr agent start n 失敗：socket closed")
        self.assertEqual(code, 4)
        self.assertEqual(out["status"], "failed")
        self.assertNotIn("screen", out)
        self.assertIn("socket closed", out["error"])
        self.assertFalse(any(c[:2] == ("pane", "read") for c in calls))

    def test_screen_is_redacted(self):
        code, out, _ = self.run_main("ghp_" + "c" * 36 + "\n" + TRUST)
        self.assertNotIn("ghp_" + "c" * 36, out["screen"])


class RunningBlockedTest(unittest.TestCase):
    def test_blocked_during_run_has_reason(self):
        d = _paths.tmpdir()
        task, schema = os.path.join(d, "t.md"), os.path.join(d, "s.json")
        open(task, "w").write("x")
        json.dump({"type": "object"}, open(schema, "w"))
        argv = ["x", "--name", "n", "--task-file", task, "--schema-file", schema,
                "--use-pane", "p", "--box", os.path.join(d, "box"), "--poll-s", "1"]
        wait = {"result": {"agent": {"agent_status": "blocked"}}}

        def fake_herdr(*a, **k):
            if a[:2] == ("agent", "read"):
                return {"raw": COMPOSER["claude"]}
            return wait if a[:2] == ("agent", "wait") else {}

        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(hd, "ensure_agent"), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd, "agent_status", return_value="blocked"), \
                mock.patch.object(hd, "screen", return_value=OUTSIDE), \
                mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            hd.main()
        self.assertEqual(cm.exception.code, 3)
        o = json.loads(out.getvalue())
        self.assertEqual(o["reason"], "outside_cwd")
        self.assertTrue(o["hint"])


if __name__ == "__main__":
    unittest.main()
