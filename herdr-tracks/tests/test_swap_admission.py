import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401
import resources  # noqa: E402


def sample(total, free):
    return dict(reachable=True, recommended_parallel=2, running_teams=0,
                swap_total_mb=total, swap_free_mb=free)


class SwapAdmissionTest(unittest.TestCase):
    def test_restart_does_not_require_new_team_capacity(self):
        for limits in (dict(cpu_busy_pct=95), dict(recommended_parallel=0)):
            with self.subTest(limits=limits):
                host = dict(sample(8192, 1024), **limits)
                ok, reason = resources.wait_until_admit(lambda: host, {}, timeout=0)
                self.assertTrue(ok, reason)

    def test_unreadable_swap(self):
        for total, free in ((8192, None), (None, None)):
            with self.subTest(total=total):
                ok, reason = resources.can_admit(sample(total, free), {})
                self.assertFalse(ok)
                self.assertIn("swap", reason.lower())

    def test_probe_without_swap_is_refused(self):
        metrics = resources.parse_probe("cpu_cores=8\nmem_total_kb=16777216\nmem_available_kb=8388608\nprobe_ok=1\n")
        ok, reason = resources.can_admit(dict(metrics, reachable=True, recommended_parallel=2), {}, running=0)
        self.assertFalse(ok)
        self.assertIn("swap", reason.lower())

    def test_cli_reports_swap_of_this_host(self):
        meminfo = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
        total_kb = next(int(line.split()[1]) for line in meminfo if line.startswith("SwapTotal:"))
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "local.toml"
            config.write_text("[resources]\n", encoding="utf-8")
            done = subprocess.run([sys.executable, "-I", resources.__file__, "--config", str(config), "--local-only"],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        host = json.loads(done.stdout)["hosts"][0]
        self.assertTrue(host["reachable"])
        self.assertEqual(host.get("swap_total_mb"), total_kb // 1024)
        self.assertIsInstance(host.get("swap_free_mb"), int)
        self.assertGreaterEqual(host["swap_free_mb"], 0)
        self.assertLessEqual(host["swap_free_mb"], host["swap_total_mb"])

    def test_wait_for_recovery_is_bounded(self):
        wait = getattr(resources, "wait_until_admit", None)
        self.assertTrue(callable(wait), "wait_until_admit")
        low, healthy = sample(8192, 0), sample(8192, 8192)
        for name, before, admitted in (("ready", 0, True), ("recovers", 2, True), ("expires", 50, False)):
            with self.subTest(name=name):
                now, naps = [0], []
                states = iter([low] * before + [healthy])

                def sleep(seconds):
                    naps.append(seconds)
                    now[0] += seconds

                ok, reason = wait(lambda: next(states), {}, timeout=60, interval=20,
                                  sleep=sleep, clock=lambda: now[0])
                self.assertEqual(ok, admitted)
                self.assertLessEqual(now[0], 60)
                if name == "ready":
                    self.assertEqual(naps, [])
                else:
                    self.assertGreater(now[0], 0)
                if not admitted:
                    self.assertIn("swap", reason.lower())

    def test_swap_threshold(self):
        cfg = {"resources": {"swap_free_low_mb": 512}}
        self.assertEqual(resources.can_admit(sample(0, 0), cfg), (True, "ok"))
        self.assertEqual(resources.can_admit(sample(8192, 317), {"resources": {"swap_free_low_mb": 256}}),
                         (True, "ok"))
        for free, config in ((317, cfg), (0, {})):
            with self.subTest(free=free):
                ok, reason = resources.can_admit(sample(8192, free), config)
                self.assertFalse(ok)
                self.assertTrue(reason.startswith("overloaded"))
                self.assertIn("swap", reason.lower())
                if config:
                    self.assertIn(str(free), reason)
                    self.assertIn("512", reason)

    def test_swap_probe(self):
        for total, free in ((8192, 317), (0, 0)):
            with self.subTest(total=total):
                metrics = resources.parse_probe(
                    "cpu_cores=8\nmem_total_kb=16777216\nmem_available_kb=8388608\n"
                    f"swap_total_kb={total * 1024}\nswap_free_kb={free * 1024}\nprobe_ok=1\n"
                )
                self.assertEqual((metrics.get("swap_total_mb"), metrics.get("swap_free_mb")), (total, free))

    def test_expired_wait_reports_swap_numbers(self):
        host = dict(sample(8192, 317), pids_remaining=100)
        ok, reason = resources.wait_until_admit(lambda: host, {"resources": {"swap_free_low_mb": 512}}, timeout=0)
        self.assertFalse(ok)
        self.assertIn("317", reason)
        self.assertIn("512", reason)
