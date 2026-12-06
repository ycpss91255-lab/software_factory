"""lead 一律在 <ws>/src 啟動（#388）：skill 由 repo 內 .claude/skills 提供，在 <ws>（非 git 上層）啟動時載入不到。

強制：coordinator dispatch 以 --ws 推出 lead 的 pane 工作目錄 <ws>/src（--cwd 只交給 lead_run 給 reviewer／tester 用）；
lead.launch 與 coordinator.dispatch 在任何 herdr 呼叫之前檢查工作目錄是 src，不是就丟 ValueError。
繞過測試：lead 在 <ws> 啟動預期失敗，且沒有任何 herdr 呼叫。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
import lead  # noqa: E402
from test_coordinator_cli import Env, cli  # noqa: E402


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class LeadLaunchCwdTest(unittest.TestCase):
    def test_launch_in_ws_is_refused_before_any_herdr_call(self):
        calls = []
        with self.assertRaises(ValueError):
            lead.launch(7, "cfg.toml", "w1", "/work/proj_ws", "acct", coordinator="coord-main",
                        herdr=lambda *a: calls.append(a) or {}, sleep=lambda s: None, box=_paths.tmpdir())
        self.assertEqual([], calls)

    def test_launch_in_ws_with_trailing_slash_is_refused(self):
        with self.assertRaises(ValueError):
            lead.launch(7, "cfg.toml", "w1", "/work/proj_ws/", "acct", coordinator="coord-main",
                        herdr=lambda *a: {}, sleep=lambda s: None, box=_paths.tmpdir())

    def test_require_src_cwd_accepts_src(self):
        self.assertEqual("/work/proj_ws/src", lead.require_src_cwd("/work/proj_ws/src/"))

    def test_coordinator_dispatch_helper_refuses_ws(self):
        calls = []
        with self.assertRaises(ValueError):
            coordinator.dispatch(7, lambda argv: calls.append(argv) or (0, "{}"), cwd="/work/proj_ws", box=_paths.tmpdir())
        self.assertEqual([], calls)


class LeadPromptSkillNameTest(unittest.TestCase):
    def test_prompt_names_tdd_workflow_skill(self):
        p = lead.prompt(7, "cfg.toml", coordinator="coord-main")
        self.assertIn("tdd-workflow skill", p)
        self.assertNotIn("herdr-tracks skill", p)


class DispatchLeadCwdTest(Env):
    def _dispatch(self, cwd):
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen["cwd"], seen["cmd"] = cwd, kw.get("cmd")
            return f"i{issue}-claude-lead"
        rc, _ = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp,
                     "--cwd", cwd, "--state", self.state], launcher=launcher, now=1)
        self.assertEqual(rc, 0)
        return seen

    def test_cwd_ws_still_launches_lead_in_src(self):
        seen = self._dispatch(self.tmp)
        self.assertEqual(os.path.join(self.tmp, "src"), seen["cwd"])
        self.assertIn(f"--cwd {self.tmp}", seen["cmd"])    # reviewer／tester 的工作目錄照舊交給 lead_run

    def test_other_cwd_does_not_move_lead(self):
        self.assertEqual(os.path.join(self.tmp, "src"), self._dispatch("/elsewhere")["cwd"])


if __name__ == "__main__":
    unittest.main()
