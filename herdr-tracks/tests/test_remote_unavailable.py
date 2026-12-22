import _paths  # noqa: F401
import expand
import test_expand
from init_helpers import fake_gh_login


def setUpModule():
    fake_gh_login()


OFFLINE = dict(reachable=False, reason="timeout", recommended_parallel=4)
OVERLOADED = dict(reachable=True, cpu_busy_pct=99, recommended_parallel=4)


class RemoteUnavailableTest(test_expand.Env):
    def setUp(self):
        super().setUp()
        self.gh = test_expand.FakeGh({1: test_expand.issue(1)})
        with open(self.cfg, "a", encoding="utf-8") as f:
            for name in ("build-a", "build-b"):
                f.write(f'[[resources.hosts]]\nname="{name}"\ntest_host=true\nssh_target="{name}.invalid"\n')

    def resources(self, cfg, **kwargs):
        local = dict(name="local", local=True, reachable=True, recommended_parallel=5)
        remote = [dict(sample, name=name, local=False) for name, sample in self.samples.items()]
        return expand.capacity(cfg, collect=lambda c: {"hosts": [local] + remote}, **kwargs)

    def test_deferred_names_offline_and_overloaded_hosts(self):
        self.samples = {"build-a": OFFLINE, "build-b": OVERLOADED}
        rc, out, err = self.batch("1:a")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [])
        deferred = self.summary(out)["deferred"]
        self.assertEqual([d["issue"] for d in deferred], [1])
        for name in self.samples:
            self.assertIn(name, deferred[0]["reason"])
