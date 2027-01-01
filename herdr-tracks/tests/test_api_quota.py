import io
import json
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import test_expand
from test_coordinator_stop_hook import coordinator_stop
from test_resources import probe_out
import resources


def setUpModule():
    test_expand.setUpModule()


class ApiQuotaTest(test_expand.Env):
    def setUp(self):
        super().setUp()
        self.remaining = 37
        self.reset = "2030-01-01T00:25:09Z"
        patch = mock.patch("subprocess.run", side_effect=self.command)
        patch.start()
        self.addCleanup(patch.stop)

    def command(self, argv, **kwargs):
        if argv == ["sh", "-s"]:
            return subprocess.CompletedProcess(argv, 0, probe_out(), "")
        if argv[:3] == ["gh", "auth", "token"]:
            account = argv[argv.index("--user") + 1]
            return subprocess.CompletedProcess(argv, 0, account + "\n", "")
        if argv[:2] == ["gh", "api"]:
            if argv[2] == "user":
                return subprocess.CompletedProcess(argv, 0, "lead-acct", "")
            if "number=1" in argv:
                return subprocess.CompletedProcess(argv, 0, self.gh(*argv[1:]), "")
            if self.remaining is None:
                return subprocess.CompletedProcess(argv, 1, "", "offline")
            lead = kwargs.get("env", {}).get("GH_TOKEN") == "lead-acct"
            amount = self.remaining if lead else 4999
            if "graphql" in argv:
                data = {"data": {"rateLimit": {"remaining": amount, "resetAt": self.reset}}}
            else:
                data = {"resources": {"graphql": {"remaining": 2636, "reset": 1893457509}}}
            return subprocess.CompletedProcess(argv, 0, json.dumps(data), "")
        raise AssertionError(argv)

    def sample(self):
        out = io.StringIO()
        self.assertEqual(resources.main(["--config", self.cfg], stdout=out), 0)
        host = json.loads(out.getvalue())["hosts"][0]
        self.assertTrue(host["reachable"])
        self.assertIn("api_quota", host)
        return host["api_quota"]

    def stop_with_quota(self, remaining):
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write("[resources]\napi_quota_min=1234\n")
        self.CAP = 0
        self.gh = test_expand.FakeGh({1: test_expand.issue(1)})
        rc, out, err = self.batch("1:a")
        self.assertEqual(rc, 0, out + err)
        self.remaining = remaining
        Path(self.state).write_text("{}")
        stdin = io.StringIO('{"hook_event_name":"Stop","session_name":"coord-main","stop_hook_active":false}')
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher"), \
                mock.patch.object(sys, "argv", ["coordinator_stop.py", "--state", self.state]), \
                mock.patch.object(sys, "stdin", stdin), redirect_stdout(stdout), redirect_stderr(stderr):
            rc = coordinator_stop.main()
        self.assertEqual((rc, stderr.getvalue()), (0, ""))
        return stdout.getvalue()

    def test_stop_hook_blocks_at_quota_threshold(self):
        self.assertEqual(json.loads(self.stop_with_quota(1234))["decision"], "block")

    def test_stop_hook_allows_below_quota_threshold(self):
        self.assertEqual(self.stop_with_quota(1233), "")

    def test_lead_quota_and_reset(self):
        quota = self.sample()
        self.assertEqual(quota["remaining"], 37)
        self.assertEqual(quota["reset_at"], self.reset)

    def test_least_remaining_across_reset_times(self):
        early = "2030-01-01T00:10:09Z"
        late = "2030-01-01T00:46:10Z"
        counts = []
        for first, second, expected in (
            ((4319, late), (0, early), (0, early)),
            ((17, late), (4319, early), (17, late)),
            ((None, early), (12, late), (12, late)),
            ((0, early), (0, late), (0, early)),
            ((None, early), (None, late), (None, None)),
        ):
            with self.subTest(first=first, second=second):
                calls = []

                def run(argv, **kwargs):
                    if argv[:3] == ["gh", "api", "graphql"]:
                        self.remaining, self.reset = (first, second)[len(calls) % 2]
                        calls.append(argv)
                    return self.command(argv, **kwargs)

                with mock.patch("subprocess.run", side_effect=run):
                    quota = self.sample()
                counts.append(len(calls))
                self.assertEqual(quota["remaining"], expected[0])
                if first[0] == second[0] == 0:
                    self.assertIn(quota["reset_at"], (early, late))
                else:
                    self.assertEqual(quota["reset_at"], expected[1])
        self.assertGreater(counts[0], 1)
        self.assertEqual(len(set(counts)), 1)

    def test_expand_defers_only_when_quota_exhausted(self):
        self.CAP = 0
        self.gh = test_expand.FakeGh({1: test_expand.issue(1)})
        rc, out, err = self.batch("1:a")
        self.assertEqual(rc, 0, out + err)
        self.resources = None
        for self.remaining in (4900, None, 0):
            rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
            self.assertEqual(rc, 0, out + err)
            plan = self.summary(out)
            if self.remaining == 0:
                self.assertEqual(plan["ready"], [])
                self.assertEqual([(d["issue"], d["reason"]) for d in plan["deferred"]],
                                 [(1, "api_quota")])
            else:
                self.assertEqual(plan["ready"], [1])

    def test_unavailable_quota_is_reported(self):
        self.remaining = None
        quota = self.sample()
        self.assertIsNone(quota["remaining"])
        self.assertTrue(quota["error"])

    def test_graphql_exhausted_despite_rest_balance(self):
        self.remaining = 0
        self.assertEqual(self.sample()["remaining"], 0)

    def test_expand_defers_below_configured_threshold(self):
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write("[resources]\napi_quota_min=1234\n")
        self.CAP = 0
        self.gh = test_expand.FakeGh({1: test_expand.issue(1)})
        rc, out, err = self.batch("1:a")
        self.assertEqual(rc, 0, out + err)
        self.resources = None
        plans = {}
        for self.remaining in (1234, 1233):
            rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
            self.assertEqual(rc, 0, out + err)
            plans[self.remaining] = self.summary(out)
        self.assertEqual(plans[1234]["ready"], [1])
        self.assertEqual(plans[1233]["ready"], [])
        self.assertEqual([(d["issue"], d["reason"]) for d in plans[1233]["deferred"]], [(1, "api_quota")])
        self.assertFalse(plans[1233]["capacity"]["hosts"][0]["admit"])
