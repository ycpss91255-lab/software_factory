import unittest

import _paths  # noqa: F401
import expand
import resources
from test_resources import FakeRun, probe_out


class RemoteCapacityTest(unittest.TestCase):
    def test_invalid_flag_cannot_receive_estimated_slots(self):
        host = dict(name="one", ssh_target="one.invalid", test_host=0)
        cfg = {"resources": {"hosts": [host]}}
        try:
            cap = expand.capacity(cfg, cores=1, mem_total=None,
                                  collect=lambda c: resources.collect(c, run=FakeRun({})))
        except resources.ConfigError:
            return
        self.assertEqual(cap["slots"], 0)

    def test_recompute_joint_limit(self):
        hosts = [dict(name=name, ssh_target=name + ".invalid") for name in ("one", "two", "other")]
        cfg = {"resources": dict(hosts=hosts, per_job_cores=2, per_job_mem_mb=4096,
                                 per_agent_cores=1, per_agent_mem_mb=1024)}

        def sample(cores, mb, load=0):
            return 0, probe_out(cores=cores, load=load, avail_kb=mb * 1024), ""

        run = FakeRun({"local": sample(6, 8192), "one.invalid": sample(8, 16384, 8),
                       "two.invalid": sample(8, 4096), "other.invalid": sample(8, 16384)})

        def slots():
            return expand.capacity(cfg, collect=lambda c: resources.collect(c, run=run))["slots"]

        self.assertEqual(slots(), 2)
        for host in hosts[:2]:
            host["test_host"] = True
        values = [slots()]
        run.table["one.invalid"] = sample(8, 16384, 4)
        values.append(slots())
        run.table["one.invalid"] = sample(8, 16384)
        run.table["two.invalid"] = sample(8, 16384)
        values.append(slots())
        run.table["local"] = sample(10, 5120)
        values.append(slots())
        self.assertEqual(values, [1, 3, 6, 5])

    def test_unavailable_hosts_contribute_nothing(self):
        hosts = [dict(name=n, ssh_target=n + ".invalid", test_host=True) for n in ("one", "two")]
        cfg = {"resources": {"hosts": hosts}}
        no_swap = dict(swap_total_mb=0, swap_free_mb=0)
        local = dict(no_swap, name="local", local=True, reachable=True, recommended_parallel=5)
        for state in ("offline", "overloaded"):
            with self.subTest(state=state):
                samples = [local] + [dict(no_swap, name=h["name"], local=False, reachable=state != "offline",
                                          state=state, recommended_parallel=4) for h in hosts]
                cap = expand.capacity(cfg, collect=lambda c: {"hosts": samples})
                self.assertEqual(cap["slots"], 0)
