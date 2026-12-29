import io
import json

import _paths  # noqa: F401
import resources
import test_expand
from test_expand import setUpModule  # noqa: F401


class PidsCapacity(test_expand.Env):
    def sample(self, maximum):
        def probe(argv, stdin, timeout):
            data = ("probe_ok=1\ncpu_cores=16\nload_1m=0\nmem_total_kb=32823296\n"
                    "mem_available_kb=20887552\ncpu_busy_pct=5\n")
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
