import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import _paths  # noqa: F401
import coordinator  # noqa: E402
from init_helpers import complete_marker, state_file, topic_record  # noqa: E402
from test_expand import FakeGh, issue  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[coordinator]\nname="coord-main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\n'
       'builder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(self.ws)
        complete_marker(self.ws)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            import launch_env
            f.write(launch_env.prepare(self, CFG, self.ws))
        self.state = state_file(self.ws)
        self.launched, self.herdr_calls, self.gh_calls = [], [], []

    def launcher(self, n, *a, **kw):
        self.launched.append((n, kw))
        return f"i{n}-claude-lead"

    def herdr(self, argv):
        self.herdr_calls.append(list(argv))
        return 0, json.dumps({"result": {"agents": [], "tabs": []}})

    def gh(self, *args):
        self.gh_calls.append(list(args))
        raise RuntimeError("gh 不應被呼叫")

    def resources(self, cfg=None, running=None, machine=None):
        return {"slots": 8, "source": "test"}

    def call(self, *argv, launcher=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = coordinator.main(list(argv), run=self.herdr, launcher=launcher or self.launcher, now=100, gh=self.gh,
                                  resources=self.resources)
        return rc, out.getvalue(), err.getvalue()

    def single(self, *extra, launcher=None):
        return self.call("dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                         "--cwd", self.tmp, "--state", self.state, *extra, launcher=launcher)

    def rows(self):
        return coordinator.StatusTable.load(self.state).rows if os.path.exists(self.state) else {}


class DispatchMachineRejectedTest(Env):
    def test_single_dispatch_with_machine_is_rejected_before_any_launch(self):
        rc, out, err = self.single("--machine", "m1")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("--machine", json.loads(out.splitlines()[0])["error"])
        self.assertEqual(self.launched, [])
        self.assertEqual(self.herdr_calls, [])
        self.assertNotIn(7, self.rows())

    def test_batch_dispatch_with_machine_is_rejected_before_queueing(self):
        rc, out, err = self.call("dispatch", "--config", self.cfg, "--issues", "1:a,2:b", "--ws", self.ws,
                                 "--cwd", self.tmp, "--state", self.state, "--machine", "m1")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("--machine", json.loads(out.splitlines()[0])["error"])
        self.assertEqual(self.launched, [])
        self.assertEqual(self.herdr_calls, [])
        self.assertEqual(self.gh_calls, [])
        self.assertEqual(self.rows(), {})
        self.assertFalse(os.path.exists(os.path.splitext(self.state)[0] + ".queue.json"))


class LaunchFailureCleanupHostTest(Env):
    def test_cleanup_after_local_launch_failure_stays_on_local_host(self):
        def failing(*a, **kw):
            raise RuntimeError("herdr agent start i7-claude-lead 失敗：agent_not_ready")
        self.gh = FakeGh({7: issue(7)})
        topic_record(self.ws)
        rc, out, err = self.single(launcher=failing)
        self.assertEqual(rc, coordinator.BLOCKED_EXIT, out + err)
        self.assertTrue(self.herdr_calls)
        self.assertTrue(all("--machine" not in c for c in self.herdr_calls), self.herdr_calls)


if __name__ == "__main__":
    unittest.main()
