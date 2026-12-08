import json
import unittest

import _paths  # noqa: F401
import lead_io  # noqa: E402
from test_lead_io import SECRET, FakeRun, mk  # noqa: E402

BIG = json.dumps({"commits": [{"sha": f"{i:040x}", "message": "x" * 200} for i in range(400)]})
STDERR = "gh: HTTP 502: Bad Gateway (https://api.github.com/repos/org/repo/compare/agent...feat-7)"
ARGS = ("api", "repos/org/repo/compare/agent...feat-7")


class GhErrorStderrTest(unittest.TestCase):
    def fail_with(self, out):
        r = FakeRun()
        r.on("gh", *ARGS, rc=1, out=out)
        io, _ = mk(r)
        with self.assertRaises(lead_io.GhError) as cm:
            io.gh(*ARGS)
        return str(cm.exception)

    def test_large_stdout_keeps_stderr_in_message(self):
        msg = self.fail_with(BIG + "\n" + STDERR)
        self.assertGreater(len(BIG), 300)
        self.assertIn(STDERR, msg)

    def test_message_stays_bounded(self):
        msg = self.fail_with(BIG + "\n" + STDERR)
        self.assertLess(len(msg), 1000)

    def test_token_redacted_in_head_and_tail(self):
        msg = self.fail_with(f"token {SECRET} " + BIG + f"\n{STDERR} token={SECRET}")
        self.assertNotIn(SECRET, msg)
        self.assertIn("<REDACTED>", msg)
        self.assertIn(STDERR, msg)

    def test_short_output_kept_whole(self):
        msg = self.fail_with(STDERR)
        self.assertIn(STDERR, msg)


if __name__ == "__main__":
    unittest.main()
