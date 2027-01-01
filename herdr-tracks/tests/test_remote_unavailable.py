import os
import shutil

import _paths  # noqa: F401
import coordinator
import expand
import test_expand
from init_helpers import fake_gh_login, state_file


def setUpModule():
    fake_gh_login()


OFFLINE = dict(reachable=False, reason="timeout", recommended_parallel=4)
OVERLOADED = dict(reachable=True, cpu_busy_pct=99, recommended_parallel=4)


class RemoteUnavailableTest(test_expand.Env):
    def setUp(self):
        super().setUp()
        self.briefs = {}
        self.gh = test_expand.FakeGh({1: test_expand.issue(1)})
        with open(self.cfg, "a", encoding="utf-8") as f:
            for name in ("build-a", "build-b"):
                f.write(f'[[resources.hosts]]\nname="{name}"\ntest_host=true\nssh_target="{name}.invalid"\n')

    def resources(self, cfg, **kwargs):
        no_swap = dict(swap_total_mb=0, swap_free_mb=0)
        local = dict(no_swap, name="local", local=True, reachable=True, recommended_parallel=5)
        remote = [dict(no_swap, **sample, name=name, local=False) for name, sample in self.samples.items()]
        return expand.capacity(cfg, collect=lambda c: {"hosts": [local] + remote}, **kwargs)

    def launcher(self, n, *args, **kwargs):
        self.briefs[n] = str(kwargs)
        return super().launcher(n, *args, **kwargs)

    def test_deferred_names_offline_and_overloaded_hosts(self):
        self.samples = {"build-a": OFFLINE, "build-b": OVERLOADED}
        rc, out, err = self.batch("1:a")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [])
        deferred = self.summary(out)["deferred"]
        self.assertEqual([d["issue"] for d in deferred], [1])
        for name in self.samples:
            self.assertIn(name, deferred[0]["reason"])

    def test_dispatch_skips_unavailable_hosts(self):
        for sample in (OFFLINE, OVERLOADED):
            with self.subTest(sample=sample):
                self.samples = {"build-a": sample, "build-b": dict(reachable=True, recommended_parallel=1)}
                self.briefs = {}
                shutil.rmtree(os.path.join(self.ws, ".box"))
                self.state = state_file(self.ws)
                rc, out, err = self.batch("1:a")
                self.assertEqual(rc, 0, out + err)
                row = coordinator.StatusTable.load(self.state).rows[1]
                self.assertIn("build-b", row.values())
                self.assertIn("build-b", self.briefs[1])
                self.assertNotIn("build-a", str(row) + self.briefs[1])

    def test_batch_does_not_exceed_each_host_capacity(self):
        self.gh = test_expand.FakeGh({n: test_expand.issue(n) for n in (1, 2, 3)})
        self.samples = {"build-a": dict(reachable=True, recommended_parallel=1),
                        "build-b": dict(reachable=True, recommended_parallel=2)}
        rc, out, err = self.batch("1:a,2:b,3:c")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(sorted(self.launched), [1, 2, 3])
        rows = coordinator.StatusTable.load(self.state).rows
        chosen = [[name for name in self.samples if name in row.values()] for row in rows.values()]
        self.assertEqual(sorted(chosen), [["build-a"], ["build-b"], ["build-b"]])
