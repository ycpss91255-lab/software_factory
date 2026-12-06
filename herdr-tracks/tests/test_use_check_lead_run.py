"""lead_run 啟動前的 use 預檢（#251）：init 沒完成就不啟動、不碰 GitHub、不開任何 agent；沒有任何繞過旗標。"""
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
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import init  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
from init_helpers import complete_marker, snapshot  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[workspace]\ndefault_branch="main"\n'
       '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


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
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG + self.EXTRA_CFG)
        self.started = mock.Mock(side_effect=AssertionError("init 未完成卻啟動了 workflow"))
        self.io = mock.MagicMock()          # 預檢通過後才會被建立；被擋下時必須沒有被呼叫
        for target, m in (("run_issue_safe", self.started),):
            p = mock.patch.object(lead, target, m)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(lead_io, "LeadIO", self.io)
        p.start()
        self.addCleanup(p.stop)

    def run_main(self, *extra, env=None):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp, *extra]
        with redirect_stdout(out), redirect_stderr(err), mock.patch.dict(os.environ, env or {}):
            rc = lead_run.main(argv, home=self.home)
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
        yield "未完成", lambda: complete_marker(self.ws, states={names[0]: "missing"})

    def test_blocked_exit_6_with_json_and_nothing_started(self):
        for label, setup in self.scenarios():
            for extra in ([], ["--dry-run"]):
                with self.subTest(label, extra=extra):
                    shutil.rmtree(os.path.join(self.ws, ".herdr-tracks"), ignore_errors=True)
                    setup()
                    before = snapshot(self.tmp)
                    rc, out, _ = self.run_main(*extra)
                    self.assertEqual(rc, 6)
                    res = json.loads(out)
                    self.assertEqual(res["status"], "init-incomplete")
                    self.assertIn("init.py --ws " + self.ws, res["hint"])
                    self.assertIn("interactive mode", res["hint"])
                    self.assertEqual(snapshot(self.tmp), before)
                    self.started.assert_not_called()
                    self.io.assert_not_called()

    def test_missing_items_are_listed(self):
        name = init.items()[0].name
        complete_marker(self.ws, drop=[name])
        rc, out, _ = self.run_main()
        self.assertEqual(json.loads(out)["missing"], [name])

    def test_no_bypass_flag_or_env_unblocks(self):
        """既有的每個旗標與可能的環境變數，都不能讓缺標記的啟動過關。"""
        combos = [["--no-behavior"], ["--skip-issue-lint"], ["--skip-issue-lint", "因為測試"], ["--ignore-pr", "5"],
                  ["--base", "main"], ["--box", os.path.join(self.tmp, "box")], ["--dry-run", "--no-behavior"],
                  ["--max-failures", "99"], ["--branch-type", "fix"]]
        envs = [{}, {"HERDR_SKIP_INIT_CHECK": "1"}, {"SKIP_INIT_CHECK": "1"}, {"HERDR_TRACKS_FORCE": "1"}, {"CI": "1"}]
        for extra in combos:
            for env in envs:
                with self.subTest(extra=extra, env=env):
                    rc, out, _ = self.run_main(*extra, env=env)
                    self.assertEqual(rc, 6)
                    self.assertEqual(json.loads(out)["status"], "init-incomplete")
        self.started.assert_not_called()
        self.io.assert_not_called()

    def test_skip_flags_for_the_check_do_not_exist(self):
        for flag in ("--skip-init-check", "--no-init-check", "--force", "--skip-init", "--no-precheck", "--skip-precheck"):
            with self.subTest(flag):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    lead_run.main(["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp, flag])
                self.assertEqual(cm.exception.code, 2)
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            lead_run.main(["--help"])
        for word in ("skip-init", "no-init", "skip-precheck"):
            self.assertNotIn(word, out.getvalue())


class PassTest(Env):
    def test_complete_marker_passes_dry_run(self):
        complete_marker(self.ws)
        rc, out, err = self.run_main("--dry-run")
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["dry_run"])
        self.assertEqual(err, "")

    def test_outdated_marker_warns_on_stderr_but_runs_by_default(self):
        complete_marker(self.ws, skill_version="0.0.1")
        rc, out, err = self.run_main("--dry-run")
        self.assertEqual(rc, 0)
        json.loads(out)                       # stdout 仍是單純的 JSON
        self.assertIn("rerun init", err)


class OutdatedBlockTest(Env):
    EXTRA_CFG = '[init]\noutdated = "block"\n'

    def test_outdated_marker_blocks_when_configured(self):
        complete_marker(self.ws, skill_version="0.0.1")
        rc, out, _ = self.run_main("--dry-run")
        self.assertEqual(rc, 6)
        self.assertIn("0.0.1", json.loads(out)["error"])


class BadConfigTest(Env):
    EXTRA_CFG = '[init]\noutdated = "maybe"\n'

    def test_invalid_setting_is_a_config_error(self):
        complete_marker(self.ws)
        rc, out, _ = self.run_main("--dry-run")
        self.assertEqual(rc, 1)
        self.assertIn("outdated", json.loads(out)["error"])


if __name__ == "__main__":
    unittest.main()
