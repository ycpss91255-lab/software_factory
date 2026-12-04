"""沙箱預檢接進啟動入口（#280）：lead_run 與 coordinator dispatch 在 use 預檢之後、任何 agent／GitHub／herdr 動作之前呼叫同一個 sandbox.gate。
強制方式：預檢失敗回固定結束碼 7，lead 寫 blocked 回報（coordinator 記為被擋）；不降級、沒有任何略過旗標或環境變數。
繞過測試：假 docker 模擬連不上、缺 devel stage、非 rootless 無同意、musl 基底、路徑探測失敗，預期都停止且不啟動任何 agent。
沙箱關閉（預設）時完全不呼叫 docker，既有流程不變。"""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
import dockerenv  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
import report  # noqa: E402
import sandbox  # noqa: E402
from fake_docker import FakeDocker, NoRealProcess  # noqa: E402
from init_helpers import complete_marker, snapshot  # noqa: E402
from sandbox_helpers import DOCKERFILE  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[workspace]\ndefault_branch="main"\n'
       '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\nreviewer="rev"\n')
SANDBOX = '[sandbox]\nenabled = true\nbase_image = "proj:devel"\n'
FAILURES = {"docker 連不上": dict(reachable=False), "沒有 docker": dict(missing_binary=True),
            "非 rootless 無同意": dict(rootless=False), "musl 基底": dict(libc="musl"), "映像不在本機": dict(image_local=False),
            "路徑探測失敗": dict(path_mode="empty"), "沒有 devel stage": dict(no_dockerfile=True)}


class Exploding:
    def __call__(self, argv):
        raise AssertionError(f"沙箱關閉卻呼叫了 docker：{argv}")


class Env(NoRealProcess, unittest.TestCase):
    EXTRA_CFG = SANDBOX

    def setUp(self):
        self.block_processes()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(os.path.join(self.ws, "src"))
        with open(os.path.join(self.ws, "src", "Dockerfile"), "w", encoding="utf-8") as f:
            f.write(DOCKERFILE)
        complete_marker(self.ws)                       # use 預檢通過，才輪得到沙箱預檢
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.cfg = os.path.join(self.tmp, "c.toml")
        self.write_cfg(self.EXTRA_CFG)
        self.docker = FakeDocker()
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("DOCKER_HOST", None)
        self.use(self.docker)

    def write_cfg(self, extra):
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG + extra)

    def use(self, fake):
        dockerfile = os.path.join(self.ws, "src", "Dockerfile")
        if getattr(fake, "no_dockerfile", False) and os.path.exists(dockerfile):   # 假 docker 一切正常，但 src 沒有 devel stage 的 Dockerfile
            os.remove(dockerfile)
        p = mock.patch.object(dockerenv, "default_run", fake)
        p.start()
        self.addCleanup(p.stop)
        self.docker = fake


class LeadRunTest(Env):
    def setUp(self):
        super().setUp()
        self.started = mock.Mock(side_effect=AssertionError("預檢失敗卻啟動了 workflow"))
        self.io = mock.MagicMock()          # 預檢通過後才會被建立；被擋下時必須沒有被呼叫（建立 LeadIO 會碰 GitHub）
        self.trust = mock.Mock(side_effect=AssertionError("預檢失敗後還繼續做 src 信任檢查"))
        for obj, name, m in ((lead, "run_issue_safe", self.started), (lead_io, "LeadIO", self.io), (lead_run, "src_trust_block", self.trust)):
            p = mock.patch.object(obj, name, m)
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, *extra, env=None):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp, *extra]
        with redirect_stdout(out), redirect_stderr(err), mock.patch.dict(os.environ, env or {}):
            rc = lead_run.main(argv, home=self.home)
        return rc, out.getvalue(), err.getvalue()

    def test_every_failure_exits_7_reports_blocked_and_starts_nothing(self):
        for label, kw in FAILURES.items():
            for extra in ([], ["--dry-run"]):
                with self.subTest(label, extra=extra):
                    self.use(FakeDocker(**kw))
                    shutil.rmtree(os.path.join(self.ws, ".box"), ignore_errors=True)
                    rc, out, _ = self.run_main(*extra)
                    self.assertEqual(rc, sandbox.SANDBOX_BLOCKED_EXIT)
                    self.assertEqual(rc, 7)
                    res = json.loads(out.splitlines()[0])
                    self.assertEqual(res["status"], "sandbox-preflight-failed")
                    self.assertEqual(res["blocked"], 7)
                    self.assertTrue(res["problems"] and res["hint"])
                    self.assertIn("not downgrading", res["hint"])
                    line = res["report"]
                    self.assertEqual(report.parse_report(line)["status"], "blocked")
                    self.assertEqual(report.parse_report(line)["issue"], 7)
                    report_file = os.path.join(self.ws, ".box", "lead-7.report")
                    if "--dry-run" in extra:                   # dry-run 與其他預檢一樣不寫任何檔案（回報行仍在 stdout 的 report 欄位）
                        self.assertFalse(os.path.exists(report_file))
                    else:
                        with open(report_file, encoding="utf-8") as f:
                            self.assertEqual(f.read().strip(), line)
                    self.started.assert_not_called()
                    self.io.assert_not_called()
                    self.trust.assert_not_called()

    def test_report_file_path_can_be_overridden_for_the_coordinator(self):
        self.use(FakeDocker(reachable=False))
        path = os.path.join(self.tmp, "reports", "lead-7.report")
        rc, out, _ = self.run_main("--report-file", path)
        self.assertEqual(rc, 7)
        with open(path, encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("blocked #7 https://"))

    def test_the_gate_runs_after_use_check_so_incomplete_init_still_exits_6(self):
        shutil.rmtree(os.path.join(self.ws, ".herdr-tracks"))
        self.use(Exploding())
        rc, out, _ = self.run_main()
        self.assertEqual(rc, 6)
        self.assertEqual(json.loads(out)["status"], "init-incomplete")

    def test_no_flag_or_environment_unblocks(self):
        self.use(FakeDocker(reachable=False))
        for extra in ([], ["--no-behavior"], ["--skip-issue-lint"], ["--skip-issue-lint", "因為測試"], ["--coordinator", "c"]):
            for env in ({}, {"HERDR_TRACKS_SANDBOX": "off"}, {"HERDR_SKIP_SANDBOX": "1"}, {"CI": "1"}):
                with self.subTest(extra=extra, env=env):
                    self.assertEqual(self.run_main(*extra, env=env)[0], 7)
        self.started.assert_not_called()

    def test_skip_flags_for_the_sandbox_check_do_not_exist(self):
        for flag in ("--skip-sandbox", "--no-sandbox", "--sandbox-off", "--degrade", "--allow-no-sandbox"):
            with self.subTest(flag):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    lead_run.main(["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp, flag],
                                  home=self.home)
                self.assertEqual(cm.exception.code, 2)

    def test_invalid_sandbox_config_is_a_config_error_and_starts_nothing(self):
        for extra in (SANDBOX + 'memory = "4g"\n', SANDBOX + 'docker_socket = true\n', '[sandbox]\nenabled = "yes"\n', '[sandbox]\nenabled = true\n'):
            with self.subTest(extra):
                self.write_cfg(extra)
                rc, out, _ = self.run_main("--dry-run")
                self.assertEqual(rc, 1)
                self.assertIn("設定", json.loads(out)["error"])
        self.started.assert_not_called()

    def test_disabled_never_touches_docker_and_the_dry_run_proceeds(self):
        for extra in ("", "[sandbox]\nenabled = false\n"):
            with self.subTest(extra):
                self.write_cfg(extra)
                self.use(Exploding())
                before = snapshot(self.tmp)
                rc, out, _ = self.run_main("--dry-run")
                self.assertEqual(rc, 0, out)
                self.assertNotIn("sandbox", out)
                self.assertEqual(snapshot(self.tmp), before)

    def test_passing_preflight_lets_the_dry_run_proceed_and_warns_for_non_rootless_with_consent(self):
        rc, out, _ = self.run_main("--dry-run")
        self.assertEqual(rc, 0, out)
        from sandbox_helpers import valid_value, write_consent
        self.use(FakeDocker(rootless=False))
        write_consent(self.ws, valid_value())
        rc, out, err = self.run_main("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("rootless", err)

    def test_abandon_starts_no_agent_so_it_is_not_gated(self):
        self.use(Exploding())
        with mock.patch.object(lead_run, "run_abandon", return_value=0) as ab:
            rc, _, _ = self.run_main("--abandon", "不做了")
        self.assertEqual(rc, 0)
        ab.assert_called_once()


class CoordinatorTest(Env):
    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.tmp, "s.json")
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

    def test_every_failure_exits_7_marks_blocked_and_launches_nothing(self):
        for label, kw in FAILURES.items():
            with self.subTest(label):
                self.use(FakeDocker(**kw))
                if os.path.exists(self.state):
                    os.remove(self.state)
                rc, out, _ = self.dispatch()
                self.assertEqual(rc, 7)
                res = json.loads(out.splitlines()[0])
                self.assertEqual(res["status"], "sandbox-preflight-failed")
                self.assertEqual(res["blocked"], 7)
                self.launcher.assert_not_called()
                self.assertEqual(self.herdr_calls, [])
                self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "被擋")

    def test_no_flag_or_environment_unblocks(self):
        self.use(FakeDocker(reachable=False))
        for extra in ([], ["--no-behavior"], ["--skip-issue-lint"], ["--base", "main"], ["--machine", "m1"]):
            for env in ({}, {"HERDR_TRACKS_SANDBOX": "off"}, {"CI": "1"}):
                with self.subTest(extra=extra, env=env):
                    self.assertEqual(self.dispatch(*extra, env=env)[0], 7)
        self.launcher.assert_not_called()

    def test_use_check_still_comes_first(self):
        shutil.rmtree(os.path.join(self.ws, ".herdr-tracks"))
        self.use(Exploding())
        rc, out, _ = self.dispatch()
        self.assertEqual(rc, 6)
        self.assertFalse(os.path.exists(self.state))

    def test_disabled_does_not_touch_docker_and_launches_as_before(self):
        self.write_cfg("")
        self.use(Exploding())
        rc, out, _ = self.dispatch()
        self.assertEqual(rc, 0, out)
        self.launcher.assert_called_once()

    def test_passing_preflight_launches(self):
        rc, out, _ = self.dispatch()
        self.assertEqual(rc, 0, out)
        self.launcher.assert_called_once()

    def test_invalid_sandbox_config_is_a_config_error(self):
        self.write_cfg(SANDBOX + "cpus = 2\n")
        rc, out, _ = self.dispatch()
        self.assertEqual(rc, 1)
        self.assertIn("設定", json.loads(out.splitlines()[0])["error"])
        self.launcher.assert_not_called()


if __name__ == "__main__":
    unittest.main()
