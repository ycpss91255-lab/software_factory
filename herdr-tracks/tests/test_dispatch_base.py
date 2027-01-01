import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import coordinator  # noqa: E402
from init_helpers import fake_gh_login, state_file, topic_record  # noqa: E402
from test_coordinator_cli import Env, cli  # noqa: E402


def setUpModule():
    fake_gh_login()


class LeadCommandBaseTest(unittest.TestCase):
    def test_no_base_means_no_base_flag(self):
        cmd = coordinator.lead_run_command("/c/c.toml", 7, "demo", "/w", "/c")
        self.assertNotIn("--base", cmd)

    def test_explicit_base_is_passed_through(self):
        cmd = coordinator.lead_run_command("/c/c.toml", 7, "demo", "/w", "/c", base="release/1")
        self.assertIn("--base release/1", cmd)


class DispatchBaseTest(Env):
    workspace_suffix = ""

    def _dispatch(self, *extra):
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen["cmd"] = kw.get("cmd")
            return f"i{issue}-claude-lead"
        topic_record(self.tmp)
        rc, _ = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp,
                     "--cwd", self.tmp, "--state", state_file(self.tmp), *extra], launcher=launcher, now=1)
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
