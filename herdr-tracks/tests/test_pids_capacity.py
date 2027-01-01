import io
from unittest.mock import patch as patch_environment
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401
import resources
import test_expand
from test_coordinator_stop_hook import HOOK
from test_expand import setUpModule  # noqa: F401


class PidsCapacity(test_expand.Env):
    def sample(self, maximum):
        def probe(argv, stdin, timeout):
            data = ("probe_ok=1\ncpu_cores=16\nload_1m=0\nmem_total_kb=32823296\n"
                    "mem_available_kb=20887552\nswap_total_kb=0\nswap_free_kb=0\ncpu_busy_pct=5\n")
            if maximum is not None:
                data += f"pids_max={maximum}\npids_current=4901\n"
            return 0, data, ""

        output = io.StringIO()
        with open(self.cfg + ".local", "w", encoding="utf-8") as config:
            config.write("[resources]\n")
        rc = resources.main(["--config", config.name], run=probe, stdout=output)
        self.assertEqual(rc, 0)
        sample = json.loads(output.getvalue())
        self.assertTrue(sample["hosts"][0]["reachable"])
        return sample

    def test_remaining_pids_and_fallback_capacity(self):
        for maximum, remaining in [(4915, 14), (6000, 1099), ("max", None), (None, None)]:
            with self.subTest(maximum=maximum):
                host = self.sample(maximum)["hosts"][0]
                if remaining is None:
                    self.assertGreater(host["recommended_parallel"], 0)
                self.assertIn("pids_remaining", host)
                self.assertEqual(host["pids_remaining"], remaining)

    def test_output_distinguishes_unread_pids_from_unlimited(self):
        unread, unlimited = self.sample(None)["hosts"][0], self.sample("max")["hosts"][0]
        self.assertEqual(unread["recommended_parallel"], unlimited["recommended_parallel"])
        self.assertNotEqual(unread, unlimited)

    def own_pids(self):
        try:
            lines = Path("/proc/self/cgroup").read_text(encoding="utf-8").splitlines()
            group = next(x[3:] for x in lines if x.startswith("0::"))
            folder = Path("/sys/fs/cgroup") / group.lstrip("/")
            return int((folder / "pids.max").read_text()), int((folder / "pids.current").read_text())
        except (OSError, StopIteration, ValueError):
            return None

    def test_cli_reads_pids_of_own_cgroup(self):
        config = Path(self.tmp) / "local.toml"
        config.write_text("[resources]\n", encoding="utf-8")
        before = self.own_pids()
        done = subprocess.run([sys.executable, "-I", resources.__file__, "--config", str(config), "--local-only"],
                              capture_output=True, text=True, timeout=60)
        after = self.own_pids()
        self.assertEqual(done.returncode, 0, done.stderr)
        host = json.loads(done.stdout)["hosts"][0]
        self.assertTrue(host["reachable"])
        self.assertIn("pids_remaining", host)
        if before is None or after is None:
            self.assertIsNone(host["pids_remaining"])
        else:
            left = sorted(maximum - current for maximum, current in (before, after))
            self.assertGreaterEqual(host["pids_remaining"], left[0] - 500)
            self.assertLessEqual(host["pids_remaining"], left[1] + 500)

    def probe_shell(self, folder, maximum):
        pids = "" if maximum is None else f"echo pids_max={maximum}\necho pids_current=4901\n"
        self.program(folder, "sh", "echo cpu_cores=16\necho load_1m=0\necho mem_total_kb=32823296\n"
                                   "echo mem_available_kb=20887552\necho swap_total_kb=0\necho swap_free_kb=0\n"
                                   f"echo cpu_busy_pct=5\n{pids}echo probe_ok=1\n")

    def dry_run(self, maximum):
        self.probe_shell(Path(self.tmp), maximum)
        self.resources = None
        with patch.dict(os.environ, PATH=self.tmp + os.pathsep + os.environ["PATH"]):
            return self.call("expand", "--state", self.state, "--dry-run")

    def test_expand_defers_for_pids_only_when_limited(self):
        self.CAP = 0
        self.gh = test_expand.FakeGh({7: test_expand.issue(7)})
        rc, out, err = self.batch("7")
        self.assertEqual(rc, 0, out + err)
        for maximum in ("max", None, 6000, 4915):
            with self.subTest(maximum=maximum):
                rc, out, err = self.dry_run(maximum)
                self.assertEqual(rc, 0, out + err)
                plan = self.summary(out)
                if maximum == 4915:
                    self.assertEqual([(d["issue"], d["reason"]) for d in plan["deferred"]], [(7, "pids")])
                    self.assertEqual(plan["ready"], [])
                else:
                    self.assertEqual(plan["ready"], [7])

    def test_expand_requires_400_remaining_pids_per_team(self):
        self.CAP = 0
        self.gh = test_expand.FakeGh({7: test_expand.issue(7)})
        rc, out, err = self.batch("7")
        self.assertEqual(rc, 0, out + err)
        for remaining in (399, 400):
            with self.subTest(remaining=remaining):
                rc, out, err = self.dry_run(4901 + remaining)
                self.assertEqual(rc, 0, out + err)
                plan = self.summary(out)
                if remaining == 399:
                    self.assertEqual([(d["issue"], d["reason"]) for d in plan["deferred"]], [(7, "pids")])
                    self.assertEqual(plan["ready"], [])
                else:
                    self.assertEqual(plan["ready"], [7])
                    self.assertEqual(plan["capacity"]["hosts"][0]["slots"], 1)

    def test_expand_reports_host_not_admitted_when_pids_low(self):
        with open(self.cfg, "a", encoding="utf-8") as config:
            config.write("[resources]\nper_job_cores=16\n")
        self.CAP = 0
        self.gh = test_expand.FakeGh({7: test_expand.issue(7)})
        rc, out, err = self.batch("7")
        self.assertEqual(rc, 0, out + err)
        for maximum, admitted in [("max", True), (None, True), (6000, True), (4915, False)]:
            with self.subTest(maximum=maximum):
                rc, out, err = self.dry_run(maximum)
                self.assertEqual(rc, 0, out + err)
                hosts = self.summary(out)["capacity"]["hosts"]
                self.assertEqual([(h["name"], h["admit"]) for h in hosts], [("local", admitted)])
                self.assertEqual(hosts[0]["slots"], 1 if admitted else 0)

    def program(self, folder, name, body):
        path = folder / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o700)

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_stop_allows_low_pids_with_queued_issue(self):
        event = json.dumps({"hook_event_name": "Stop", "session_name": "coord-main", "stop_hook_active": False})
        queue = {"options": {"config": self.cfg}, "issues": {"7": {"status": "queued", "slug": "demo"}}}
        reply = json.dumps({"data": {"repository": {"issue": test_expand.issue(7)}}})
        for maximum in (6000, "max", None, 4915):
            with self.subTest(maximum=maximum):
                folder = Path(self.tmp) / f"stop-{maximum}"
                folder.mkdir()
                self.program(folder, "gh", 'case "$1 $2" in\n"auth token") echo dummy ;;\n"api user") echo lead-acct ;;\n'
                                           f"\"api graphql\") echo '{reply}' ;;\n*) exit 1 ;;\nesac\n")
                self.probe_shell(folder, maximum)
                state = folder / "state.json"
                state.write_text("{}", encoding="utf-8")
                state.with_suffix(".queue.json").write_text(json.dumps(queue), encoding="utf-8")
                done = subprocess.run([sys.executable, "-I", HOOK, "--state", str(state)], input=event,
                                      capture_output=True, text=True, env=dict(os.environ, PATH=str(folder)), timeout=60)
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                if maximum == 4915:
                    self.assertEqual(done.stdout, "")
                else:
                    response = json.loads(done.stdout)
                    self.assertEqual(response["decision"], "block")
                    self.assertIn("#7", response["reason"])

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_stop_rechecks_low_pids_with_cached_ready_issue(self):
        event = json.dumps({"hook_event_name": "Stop", "session_name": "coord-main", "stop_hook_active": False})
        queue = {"options": {"config": self.cfg}, "issues": {"7": {"status": "queued", "slug": "demo"}}}
        reply = json.dumps({"data": {"repository": {"issue": test_expand.issue(7)}}})
        folder = Path(self.tmp) / "stop-cached"
        folder.mkdir()
        self.program(folder, "gh", 'case "$1 $2" in\n"auth token") echo dummy ;;\n"api user") echo lead-acct ;;\n'
                                   f"\"api graphql\") echo '{reply}' ;;\n*) exit 1 ;;\nesac\n")
        state = folder / "state.json"
        state.write_text("{}", encoding="utf-8")
        state.with_suffix(".queue.json").write_text(json.dumps(queue), encoding="utf-8")
        outputs = []
        start = time.monotonic()
        for maximum in (6000, 4915):
            self.probe_shell(folder, maximum)
            done = subprocess.run([sys.executable, "-I", HOOK, "--state", str(state)], input=event,
                                  capture_output=True, text=True, env=dict(os.environ, PATH=str(folder)), timeout=60)
            self.assertEqual((done.returncode, done.stderr), (0, ""))
            outputs.append(done.stdout)
        self.assertLess(time.monotonic() - start, 60)
        response = json.loads(outputs[0])
        self.assertEqual(response["decision"], "block")
        self.assertIn("#7", response["reason"])
        self.assertEqual(outputs[1], "")
