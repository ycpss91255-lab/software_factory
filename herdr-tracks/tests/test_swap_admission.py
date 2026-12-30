import unittest

import _paths  # noqa: F401
import resources  # noqa: E402


def sample(total, free):
    return dict(reachable=True, recommended_parallel=2, running_teams=0,
                swap_total_mb=total, swap_free_mb=free)


class SwapAdmissionTest(unittest.TestCase):
    def test_swap_probe(self):
        for total, free in ((8192, 317), (0, 0)):
            with self.subTest(total=total):
                metrics = resources.parse_probe(
                    "cpu_cores=8\nmem_total_kb=16777216\nmem_available_kb=8388608\n"
                    f"swap_total_kb={total * 1024}\nswap_free_kb={free * 1024}\nprobe_ok=1\n"
                )
                self.assertEqual((metrics.get("swap_total_mb"), metrics.get("swap_free_mb")), (total, free))
