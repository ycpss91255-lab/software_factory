import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401,E402
import coordinator  # noqa: E402
import lead  # noqa: E402
from init_helpers import fake_gh_login, state_file, topic_record  # noqa: E402
from test_coordinator_cli import Env, cli  # noqa: E402


def setUpModule():
    fake_gh_login()


class LeadLaunchCwdTest(unittest.TestCase):
    def test_launch_in_src_is_refused_before_any_herdr_call(self):
        calls = []
        with self.assertRaises(ValueError):
            lead.launch(7, "cfg.toml", "w1", "/work/proj_ws/src", "acct", coordinator="coord-main",
                        herdr=lambda *a: calls.append(a) or {}, sleep=lambda s: None, box=_paths.tmpdir())
        self.assertEqual([], calls)

    def test_launch_in_src_with_trailing_slash_is_refused(self):
        with self.assertRaises(ValueError):
            lead.launch(7, "cfg.toml", "w1", "/work/proj_ws/src/", "acct", coordinator="coord-main",
                        herdr=lambda *a: {}, sleep=lambda s: None, box=_paths.tmpdir())

    def test_require_ws_cwd_accepts_ws(self):
        self.assertEqual("/work/proj_ws", lead.require_ws_cwd("/work/proj_ws/"))

    def test_require_ws_cwd_refuses_other_directories(self):
        for bad in ("/work/proj_ws/src", "/work/proj_ws/worktree/7/demo", "/elsewhere", "", None):
            with self.assertRaises(ValueError, msg=bad):
                lead.require_ws_cwd(bad)

    def test_coordinator_dispatch_helper_refuses_src(self):
        calls = []
        with self.assertRaises(ValueError):
            coordinator.dispatch(7, lambda argv: calls.append(argv) or (0, "{}"), cwd="/work/proj_ws/src", box=_paths.tmpdir())
        self.assertEqual([], calls)


class LeadPromptSkillNameTest(unittest.TestCase):
    def test_prompt_names_tdd_workflow_skill(self):
        p = lead.prompt(7, "cfg.toml", coordinator="coord-main")
        self.assertIn("tdd-workflow skill", p)
        self.assertNotIn("herdr-tracks skill", p)


class DispatchLeadCwdTest(Env):
    workspace_suffix = ""

    def _dispatch(self, cwd):
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen["cwd"], seen["cmd"] = cwd, kw.get("cmd")
            return f"i{issue}-claude-lead"
        topic_record(self.tmp)
        rc, _ = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp,
                     "--cwd", cwd, "--state", state_file(self.tmp)], launcher=launcher, now=1)
        self.assertEqual(rc, 0)
        return seen

    def test_lead_is_launched_in_ws(self):
        seen = self._dispatch(os.path.join(self.tmp, "src"))
        self.assertEqual(self.tmp, seen["cwd"])
        self.assertIn(f"--cwd {os.path.join(self.tmp, 'src')}", seen["cmd"])

    def test_other_cwd_does_not_move_lead(self):
        self.assertEqual(self.tmp, self._dispatch("/elsewhere")["cwd"])


if __name__ == "__main__":
    unittest.main()
