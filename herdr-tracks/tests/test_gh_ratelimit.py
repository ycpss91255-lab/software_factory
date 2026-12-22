import json
import time
import unittest
from datetime import datetime, timezone

import _paths  # noqa: F401
import coordinator
import lead_io


class RateLimitTest(unittest.TestCase):
    def setUp(self):
        self.errors = []
        self.calls = []
        self.waits = []
        self.io = lead_io.LeadIO("org/repo", "lead", run=self.run_gh,
                                 sleep=self.waits.append, clock=lambda: sum(self.waits))

    def run_gh(self, args, env, stdin=None):
        if args[1] == "auth":
            return 0, "fake-token"
        if args[1:3] == ["api", "user"]:
            return 0, "lead"
        if args[1] == "api":
            if hasattr(self, "reset"):
                quota = {"remaining": 0, "resetAt": self.reset}
                if "--jq" in args or "-q" in args:
                    return 0, self.reset
                return 0, json.dumps({"data": {"rateLimit": quota}})
            return 1, "quota unavailable"
        self.calls.append((args, stdin))
        if self.errors:
            return 1, self.errors.pop(0)
        return 0, "ok"

    def test_backoff(self):
        self.errors = ["GraphQL: API rate limit already exceeded for user ID 42.",
                       "gh: secondary rate limit"]
        self.assertEqual(self.io._gh("issue", "view", "784"), (0, "ok"))
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len(self.waits), 2)
        self.assertGreater(self.waits[0], 0)
        self.assertGreater(self.waits[1], self.waits[0])

    def test_permission_denied(self):
        self.errors = ["HTTP 403: Resource not accessible by integration"]
        with self.assertRaisesRegex(lead_io.GhError, "403"):
            self.io._gh("issue", "view", "784")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.waits, [])

    def test_retry_after(self):
        self.errors = ["HTTP 403\nRetry-After: 7", "HTTP 429\nRetry-After: 11"]
        self.assertEqual(self.io._gh("issue", "view", "784"), (0, "ok"))
        self.assertEqual(self.waits, [7, 11])

    def test_reset_at(self):
        self.errors = ["GraphQL: API rate limit already exceeded for user ID 42."]
        self.reset = datetime.fromtimestamp(time.time() + 37, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(self.io._gh("issue", "view", "784"), (0, "ok"))
        self.assertAlmostEqual(sum(self.waits), 37, delta=2)

    def test_exhausted(self):
        self.errors = ["HTTP 429\nRetry-After: 10"] * 10000
        with self.assertRaisesRegex(lead_io.GhError, "(?i)rate limit|限流"):
            self.io._gh("issue", "view", "784")
        self.assertGreater(len(self.calls), 1)
        self.assertTrue(self.errors)
        self.assertGreaterEqual(sum(self.waits), 10)

    def test_decide(self):
        self.errors = ["secondary rate limit"]
        result = coordinator.decide(self.io, "issue", 784, "return", "依 #784", "補上測試")
        self.assertEqual(result, "ok")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[0], self.calls[1])

    def test_remaining_quota_uses_backoff(self):
        self.errors = ["GraphQL: API rate limit already exceeded for user ID 42."]
        reset = datetime.fromtimestamp(time.time() + 3000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        quota = json.dumps({"data": {"rateLimit": {"remaining": 2501, "resetAt": reset}}})

        def run(args, env, stdin=None):
            if args[1] == "api" and args[2] != "user":
                return 0, quota
            return self.run_gh(args, env, stdin)

        io = lead_io.LeadIO("org/repo", "lead", run=run,
                            sleep=self.waits.append, clock=lambda: sum(self.waits))
        self.assertEqual(io._gh("issue", "view", "784"), (0, "ok"))
        self.assertEqual(len(self.waits), 1)
        self.assertGreater(self.waits[0], 0)
        self.assertLess(self.waits[0], 2900)

    def test_unchecked_call_retries(self):
        self.errors = ["gh: secondary rate limit"]
        self.assertEqual(self.io._gh("pr", "checks", "7", check=False), (0, "ok"))
        self.assertEqual(len(self.calls), 2)

    def test_failed_check_named_rate_limit_tests_is_not_retried(self):
        output = json.dumps([{"name": "rate limit tests", "bucket": "fail"}])
        self.errors = [output]
        result = self.io._gh("pr", "checks", "7", "-R", "org/repo", "--required",
                             "--json", "name,bucket", check=False)
        self.assertEqual(result, (1, output))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.waits, [])

    def test_decide_auth_rate_limited(self):
        pending = ["gh: secondary rate limit"]

        def run(args, env, stdin=None):
            if args[1:3] == ["api", "user"] and pending:
                return 1, pending.pop()
            return self.run_gh(args, env, stdin)

        io = lead_io.LeadIO("org/repo", "lead", run=run,
                            sleep=self.waits.append, clock=lambda: sum(self.waits))
        result = coordinator.decide(io, "issue", 784, "return", "依 #784", "補上測試")
        self.assertEqual(result, "ok")
        self.assertEqual(len(self.calls), 1)
        self.assertGreater(sum(self.waits), 0)
