"""dispatch 的 --base（#183）：沒給時不傳給 lead（由 lead_run.py 解析預設分支，#176）；明確給時才原樣傳遞。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
from test_coordinator_cli import Env, cli  # noqa: E402


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class LeadCommandBaseTest(unittest.TestCase):
    def test_no_base_means_no_base_flag(self):
        cmd = coordinator.lead_run_command("/c/c.toml", 7, "demo", "/w", "/c")
        self.assertNotIn("--base", cmd)

    def test_explicit_base_is_passed_through(self):
        cmd = coordinator.lead_run_command("/c/c.toml", 7, "demo", "/w", "/c", base="release/1")
        self.assertIn("--base release/1", cmd)


class DispatchBaseTest(Env):
    def _dispatch(self, *extra):
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen["cmd"] = kw.get("cmd")
            return f"i{issue}-claude-lead"
        rc, _ = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp,
                     "--cwd", self.tmp, "--state", self.state, *extra], launcher=launcher, now=1)
        self.assertEqual(rc, 0)
        return seen["cmd"]

    def test_dispatch_without_base_omits_flag(self):
        self.assertNotIn("--base", self._dispatch())

    def test_dispatch_with_base_passes_it(self):
        self.assertIn("--base agent", self._dispatch("--base", "agent"))

    def test_source_has_no_hardcoded_main_default(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "use", "coordinator.py"), encoding="utf-8").read()
        self.assertNotIn('base="main"', src)
        self.assertNotIn('"--base", default="main"', src)


if __name__ == "__main__":
    unittest.main()
