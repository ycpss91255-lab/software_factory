import unittest

import _paths  # noqa: F401
import resources  # noqa: E402


def sample(total, free):
    return dict(reachable=True, recommended_parallel=2, running_teams=0,
                swap_total_mb=total, swap_free_mb=free)


class SwapAdmissionTest(unittest.TestCase):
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
