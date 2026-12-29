import io
import json

import _paths  # noqa: F401
import resources
import expand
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

    def test_expand_defers_for_pids_only_when_limited(self):
        self.CAP = 0
        self.gh = test_expand.FakeGh({7: test_expand.issue(7)})
        rc, out, err = self.batch("7")
        self.assertEqual(rc, 0, out + err)
        for maximum in ("max", None, 6000, 4915):
            with self.subTest(maximum=maximum):
                sample = self.sample(maximum)
                self.resources = lambda cfg, **kw: expand.capacity(cfg, collect=lambda _: sample, **kw)
                rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
                self.assertEqual(rc, 0, out + err)
                plan = self.summary(out)
                if maximum == 4915:
                    self.assertEqual([(d["issue"], d["reason"]) for d in plan["deferred"]], [(7, "pids")])
                    self.assertEqual(plan["ready"], [])
                else:
                    self.assertEqual(plan["ready"], [7])
