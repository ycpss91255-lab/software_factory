import json
import os
import shutil

import _paths  # noqa: F401
import coordinator
import expand
import resources
import test_expand
from init_helpers import fake_gh_login, state_file
from test_resources import FakeRun, probe_out


def setUpModule():
    fake_gh_login()


NO_SWAP = dict(swap_total_mb=0, swap_free_mb=0)


class RemoteDispatchTest(test_expand.Env):
    def setUp(self):
        super().setUp()
        self.gh = test_expand.FakeGh({1: test_expand.issue(1)})
        self.available = 0
        self.briefs = []
        with open(self.cfg, "a", encoding="utf-8") as f:
            for name in ("build-a", "build-b"):
                f.write(f'[[resources.hosts]]\nname="{name}"\ntest_host=true\n'
                        f'ssh_target="{name}.invalid"\nssh_key="private-fixture"\n')

    def resources(self, cfg, **kwargs):
        hosts = [dict(NO_SWAP, name="local", local=True, reachable=True, recommended_parallel=5)]
        for h in cfg["resources"]["hosts"]:
            hosts.append(dict(NO_SWAP, name=h["name"], local=False, reachable=True,
                              recommended_parallel=self.available if h["name"] == "build-b" else 0))
        return expand.capacity(cfg, collect=lambda c: {"hosts": hosts}, **kwargs)

    def launcher(self, n, *args, **kwargs):
        self.briefs.append(str(kwargs))
        return super().launcher(n, *args, **kwargs)

    def check_output(self, result):
        rc, out, err = result
        self.assertEqual(rc, 0, out + err)
        rows = coordinator.StatusTable.load(self.state).rows
        for secret in (".invalid", "private-fixture"):
            self.assertNotIn(secret, out + err + json.dumps(rows) + str(self.briefs))
        return self.summary(out)

    def single(self):
        return self.call("dispatch", "--config", self.cfg, "--issue", "1", "--slug", "a",
                         "--ws", self.ws, "--cwd", self.tmp, "--state", self.state)

    def test_single_dispatch_refuses_exhausted_hosts(self):
        rc, out, err = self.single()
        self.assertEqual(self.launched, [], out + err)
        self.assertNotEqual(self.states().get(1), "進行中")

    def test_single_dispatch_records_available_host(self):
        self.available = 1
        rc, out, err = self.single()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [1])
        row = coordinator.StatusTable.load(self.state).rows[1]
        self.assertIn("build-b", row.values())
        self.assertIn("build-b", self.briefs[0])
        for secret in (".invalid", "private-fixture"):
            self.assertNotIn(secret, out + err + json.dumps(row) + str(self.briefs))

    def test_single_refusal_names_exhausted_hosts(self):
        rc, out, err = self.single()
        for name in ("build-a", "build-b"):
            self.assertIn(name, out + err)
        rows = coordinator.StatusTable.load(self.state).rows
        for secret in (".invalid", "private-fixture"):
            self.assertNotIn(secret, out + err + json.dumps(rows))

    def test_single_dispatch_refuses_exhausted_local_host(self):
        def full_local(cfg, **kwargs):
            hosts = [dict(NO_SWAP, name="local", local=True, reachable=True, recommended_parallel=0)]
            hosts += [dict(NO_SWAP, name=h["name"], local=False, reachable=True, recommended_parallel=4)
                      for h in cfg["resources"]["hosts"]]
            return expand.capacity(cfg, collect=lambda c: {"hosts": hosts}, **kwargs)

        self.resources = full_local
        rc, out, err = self.single()
        self.assertEqual(self.launched, [], out + err)
        self.assertNotEqual(self.states().get(1), "進行中")

    def test_single_dispatch_rejects_invalid_host_settings(self):
        run = FakeRun({"local": (0, probe_out(), "")})
        self.resources = lambda cfg, **kwargs: expand.capacity(
            cfg, collect=lambda c: resources.collect(c, run=run), **kwargs)
        for label, flags in (("zero", ["0"]), ("text", ['"true"']), ("duplicate", ["true", "true"])):
            with self.subTest(label=label):
                self.launched = []
                shutil.rmtree(os.path.join(self.ws, ".box"))
                self.state = state_file(self.ws)
                with open(self.cfg, "w", encoding="utf-8") as f:
                    f.write(test_expand.CFG)
                    for flag in flags:
                        f.write(f'[[resources.hosts]]\nname="build-a"\nssh_target="build-a.invalid"\ntest_host={flag}\n')
                rc, out, err = self.single()
                self.assertEqual(self.launched, [], out + err)
                self.assertNotEqual(rc, 0, out + err)

    def test_expand_names_exhausted_hosts(self):
        self.CAP = 0
        self.resources = super().resources
        self.check_output(self.batch("1:a"))
        del self.resources
        summary = self.check_output(self.call("expand", "--state", self.state))
        self.assertEqual(self.launched, [])
        self.assertEqual([d["issue"] for d in summary["deferred"]], [1])
        for name in ("build-a", "build-b"):
            self.assertIn(name, summary["deferred"][0]["reason"])

    def test_dispatch_passes_only_available_alias(self):
        self.available = 1
        summary = self.check_output(self.batch("1:a"))
        self.assertEqual(summary["dispatched"], [1])
        row = coordinator.StatusTable.load(self.state).rows[1]
        self.assertIn("build-b", row.values())
        self.assertIn("build-b", self.briefs[0])
