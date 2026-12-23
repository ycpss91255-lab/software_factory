import io
import json
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone

import _paths
import lead_io
import lead_run
from test_lead_run import RESOLVED


class QuotaRetryTest(unittest.TestCase):
    def read_issue(self, header=None):
        output = io.StringIO()
        attempts, samples, waits, notices = [], [], [], []
        now = int(time.time())

        def sleep(seconds):
            notices.append(output.getvalue())
            waits.append(seconds)

        def run(args, env, stdin=None):
            if args[1] == "auth":
                return 0, "fake-token"
            if args[1:3] == ["api", "user"]:
                return 0, "lead-acct"
            if args[1:3] == ["api", "graphql"]:
                loose = len(samples) % 2 == 0
                samples.append(args)
                reset = datetime.fromtimestamp(now + (300 if loose else 37), timezone.utc)
                quota = {"remaining": 4319 if loose else 0, "resetAt": reset.strftime("%Y-%m-%dT%H:%M:%SZ")}
                return 0, json.dumps({"data": {"rateLimit": quota}})
            self.assertEqual(args[1:3], ["issue", "view"])
            attempts.append(sum(waits))
            if len(attempts) == 1:
                error = "GraphQL: API rate limit already exceeded"
                if header is not None:
                    error += f"\nX-RateLimit-Reset: {now + header}"
                return 1, error
            return 0, json.dumps({"body": "ready", "labels": [], "comments": []})

        tmp = _paths.tmpdir()
        client = lead_io.LeadIO("o/r", "lead-acct", run=run, sleep=sleep, clock=lambda: sum(waits))
        runner = lead_run.Runner(client, None, None, None, RESOLVED, 7, "demo", "o/r",
                                 tmp, tmp, tmp, "driver", "workspace")
        runner.bind(client)
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(runner.issue_text(7), "ready")
        self.assertEqual(len(attempts), 2)
        return attempts[1], samples, "".join(notices), now

    def test_retry_at_reset(self):
        for header, expected in ((None, 37), (19, 19), (-10, 0)):
            with self.subTest(header=header):
                delay, samples, _, _ = self.read_issue(header)
                self.assertAlmostEqual(delay, expected, delta=2)
                if header is not None:
                    self.assertFalse(samples)

    def test_notice_before_quota_wait(self):
        _, _, notice, now = self.read_issue(19)
        self.assertRegex(notice.replace("lead-acct", ""), r"(?i)lead|領隊|組長")
        self.assertRegex(notice, r"(?i)額度|限流|quota|rate.limit")
        reset = datetime.fromtimestamp(now + 19, timezone.utc)
        times = {str(now + 19), reset.strftime("%H:%M:%S"), reset.astimezone().strftime("%H:%M:%S")}
        self.assertTrue(any(t in notice for t in times), notice)

    def delay_with_quotas(self, *quotas):
        attempts, samples, waits = [], [], []
        now = int(time.time())

        def run(args, env, stdin=None):
            if args[1] == "auth":
                return 0, "fake-token"
            if args[1:3] == ["api", "user"]:
                return 0, "lead-acct"
            if args[1:3] == ["api", "graphql"]:
                quota = quotas[len(samples) % len(quotas)]
                samples.append(args)
                if quota is None:
                    return 1, "quota unavailable"
                reset = datetime.fromtimestamp(now + quota[1], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                return 0, json.dumps({"data": {"rateLimit": {"remaining": quota[0], "resetAt": reset}}})
            self.assertEqual(args[1:3], ["issue", "view"])
            attempts.append(sum(waits))
            if len(attempts) == 1:
                return 1, "GraphQL: API rate limit already exceeded"
            return 0, json.dumps({"body": "ready", "labels": [], "comments": []})

        tmp = _paths.tmpdir()
        client = lead_io.LeadIO("o/r", "lead-acct", run=run, sleep=waits.append, clock=lambda: sum(waits))
        runner = lead_run.Runner(client, None, None, None, RESOLVED, 7, "demo", "o/r",
                                 tmp, tmp, tmp, "driver", "workspace")
        runner.bind(client)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(runner.issue_text(7), "ready")
        self.assertEqual(len(attempts), 2)
        return attempts[1]

    def test_past_reset_without_header_retries_immediately(self):
        self.assertAlmostEqual(self.delay_with_quotas((0, -10)), 0, delta=2)

    def test_failed_first_sample_still_waits_until_reset(self):
        self.assertAlmostEqual(self.delay_with_quotas(None, (0, 37)), 37, delta=2)

    def test_notice_without_header_shows_queried_reset(self):
        _, _, notice, now = self.read_issue()
        self.assertRegex(notice.replace("lead-acct", ""), r"(?i)lead|領隊|組長")
        self.assertRegex(notice, r"(?i)額度|限流|quota|rate.limit")
        reset = datetime.fromtimestamp(now + 37, timezone.utc)
        times = {str(now + 37), reset.strftime("%H:%M:%S"), reset.astimezone().strftime("%H:%M:%S")}
        self.assertTrue(any(t in notice for t in times), notice)
