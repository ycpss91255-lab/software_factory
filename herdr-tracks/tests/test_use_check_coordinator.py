import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import coordinator  # noqa: E402
import init  # noqa: E402
from init_helpers import complete_marker, snapshot, state_file, topic_record  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[coordinator]\nname="coord-main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class Env(unittest.TestCase):
    EXTRA_CFG = ""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(self.ws)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG + self.EXTRA_CFG)
        self.state = state_file(self.ws)
        self.herdr_calls = []
        self.launcher = mock.Mock(return_value="i7-claude-lead")

    def herdr(self, argv):
        self.herdr_calls.append(argv)
        return 0, ""

    def dispatch(self, *extra, env=None):
        out, err = io.StringIO(), io.StringIO()
        argv = ["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp,
                "--state", self.state, *extra]
        with redirect_stdout(out), redirect_stderr(err), mock.patch.dict(os.environ, env or {}):
            rc = coordinator.main(argv, run=self.herdr, launcher=self.launcher, now=100)
        return rc, out.getvalue(), err.getvalue()


class BlockedTest(Env):
    def write_corrupt(self):
        os.makedirs(os.path.dirname(init.marker_path(self.ws)))
        with open(init.marker_path(self.ws), "w", encoding="utf-8") as f:
            f.write("{壞掉")

    def scenarios(self):
        names = [i.name for i in init.items()]
        yield "無標記", lambda: None
        yield "損毀", self.write_corrupt
        yield "缺項", lambda: complete_marker(self.ws, drop=[names[0]])
        yield "未完成", lambda: complete_marker(self.ws, states={names[0]: "conflict"})

    def test_blocked_exit_6_and_nothing_launched_or_written(self):
        for label, setup in self.scenarios():
            with self.subTest(label):
                shutil.rmtree(os.path.join(self.ws, ".herdr-tracks"), ignore_errors=True)
                setup()
                before = snapshot(self.tmp)
                rc, out, _ = self.dispatch()
                self.assertEqual(rc, 6)
                res = json.loads(out.splitlines()[0])
                self.assertEqual(res["status"], "init-incomplete")
                self.assertIn("init.py --ws " + self.ws, res["hint"])
                self.assertIn("interactive mode", res["hint"])
                self.launcher.assert_not_called()
                self.assertEqual(self.herdr_calls, [])
                self.assertEqual(snapshot(self.tmp), before)
                self.assertFalse(os.path.exists(self.state))

    def test_missing_items_are_listed(self):
        name = init.items()[0].name
        complete_marker(self.ws, drop=[name])
        rc, out, _ = self.dispatch()
        self.assertEqual(json.loads(out.splitlines()[0])["missing"], [name])

    def test_no_bypass_flag_or_env_unblocks(self):
        combos = [["--no-behavior"], ["--skip-issue-lint"], ["--skip-issue-lint", "因為測試"], ["--base", "main"],
                  ["--machine", "m1"], ["--coordinator", "c"], ["--branch-type", "fix"]]
        envs = [{}, {"HERDR_SKIP_INIT_CHECK": "1"}, {"SKIP_INIT_CHECK": "1"}, {"CI": "1"}]
        for extra in combos:
            for env in envs:
                with self.subTest(extra=extra, env=env):
                    rc, out, _ = self.dispatch(*extra, env=env)
                    self.assertEqual(rc, 6)
        self.launcher.assert_not_called()
        self.assertEqual(self.herdr_calls, [])

    def test_skip_flags_for_the_check_do_not_exist(self):
        for flag in ("--skip-init-check", "--no-init-check", "--force", "--skip-init", "--no-precheck"):
            with self.subTest(flag):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    coordinator.main(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                                      "--cwd", self.tmp, "--state", self.state, flag], run=self.herdr, launcher=self.launcher)
                self.assertEqual(cm.exception.code, 2)
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            coordinator.main(["dispatch", "--help"])
        for word in ("skip-init", "no-init", "precheck"):
            self.assertNotIn(word, out.getvalue())


class PassTest(Env):
    def setUp(self):
        super().setUp()
        topic_record(self.ws)

    def test_complete_marker_dispatches(self):
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        complete_marker(self.ws, home=home)
        import launch_env
        config = CFG.replace("[roles]\n", '[roles]\ncode_review="claude"\n')
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(launch_env.prepare(self, config, self.ws, home))
        rc, out, err = self.dispatch(env={"HOME": home})
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["agent"], "i7-claude-lead")
        self.launcher.assert_called_once()
        self.assertNotRegex(err, "(?i)warning|警告")

    def test_outdated_marker_warns_on_stderr_but_dispatches_by_default(self):
        complete_marker(self.ws, skill_version="0.0.1")
        import launch_env
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(launch_env.prepare(self, CFG, self.ws))
        rc, out, err = self.dispatch()
        self.assertEqual(rc, 0)
        json.loads(out)
        self.assertIn("rerun init", err)
        self.launcher.assert_called_once()


class OutdatedBlockTest(Env):
    EXTRA_CFG = '[init]\noutdated = "block"\n'

    def test_outdated_marker_blocks_when_configured(self):
        complete_marker(self.ws, skill_version="0.0.1")
        rc, out, _ = self.dispatch()
        self.assertEqual(rc, 6)
        self.launcher.assert_not_called()


class BadConfigTest(Env):
    EXTRA_CFG = '[init]\noutdated = "maybe"\n'

    def test_invalid_setting_is_a_config_error_and_launches_nothing(self):
        complete_marker(self.ws)
        rc, out, _ = self.dispatch()
        self.assertEqual(rc, 1)
        self.assertIn("outdated", json.loads(out)["error"])
        self.launcher.assert_not_called()


class SameGateTest(unittest.TestCase):
    def test_both_entries_use_the_same_gate_function(self):
        here = os.path.join(os.path.dirname(__file__), "..", "use")
        for name in ("lead_run.py", "coordinator.py"):
            with open(os.path.join(here, name), encoding="utf-8") as f:
                src = f.read()
            self.assertIn("use_check.gate(", src, name)
            self.assertNotIn("load_marker", src, name)


if __name__ == "__main__":
    unittest.main()
