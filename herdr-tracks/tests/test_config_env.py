"""設定檔路徑傳遞（#174）：lead 啟動、worktree 建立與清理都要帶入同一個 --config，讓自動信任生效。只傳路徑，不傳 token。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import coordinator  # noqa: E402
import lead_run  # noqa: E402
from test_lead_run import FakeDrive, FakeIO, make  # noqa: E402


class LeadCommandEnvTest(unittest.TestCase):
    def test_command_prefixes_config_env(self):
        cmd = coordinator.lead_run_command("/c/my conf.toml", 7, "demo", "/w", "/c")
        self.assertTrue(cmd.startswith("HERDR_TRACKS_CONFIG='/c/my conf.toml' python3"), cmd)
        self.assertIn("--config '/c/my conf.toml'", cmd)

    def test_command_has_no_token(self):
        cmd = coordinator.lead_run_command("/c/c.toml", 7, "demo", "/w", "/c")
        self.assertNotIn("GH_TOKEN", cmd)


class RunnerConfigEnvTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_worktree_add_gets_config_env(self):
        r, d, cmds = make(self.tmp, config="/c/c.toml")
        r.ensure_worktree()
        add = [c for c in cmds if any("worktree-add.sh" in x for x in c)][0]
        self.assertEqual(add[0], "env")
        self.assertIn("HERDR_TRACKS_CONFIG=/c/c.toml", add)

    def test_worktree_add_without_config_has_no_env(self):
        r, d, cmds = make(self.tmp)
        r.ensure_worktree()
        add = [c for c in cmds if any("worktree-add.sh" in x for x in c)][0]
        self.assertNotIn("HERDR_TRACKS_CONFIG", " ".join(add))

    def test_worktree_add_never_sets_dir_name_env(self):
        r, d, cmds = make(self.tmp, config="/c/c.toml")
        r.ensure_worktree()
        add = [c for c in cmds if any("worktree-add.sh" in x for x in c)][0]
        self.assertNotIn("WT_DIR_NAME", " ".join(add))   # 目錄固定為 worktree/<issue>/<slug>（#238）
        self.assertIn("HERDR_TRACKS_CONFIG=/c/c.toml", add)

    def test_runner_no_longer_accepts_wt_dir(self):
        with self.assertRaises(TypeError):
            make(self.tmp, wt_dir=".wt")

    def _cleanup_cmd(self, **kw):
        r, d, cmds = make(self.tmp, io=FakeIO(), **kw)
        r.ctx["pr"] = 12

        def sh(argv, timeout=None):
            cmds.append(list(argv))
            return 0, ""
        r.sh = sh
        r.cleanup(7)
        return [c for c in cmds if "cleanup.py" in " ".join(c)][0]

    def test_cleanup_gets_trust_script_when_config_given(self):
        c = self._cleanup_cmd(config="/c/c.toml")
        self.assertIn("--trust-script", c)
        self.assertTrue(c[c.index("--trust-script") + 1].endswith("trust.py"))

    def test_cleanup_without_config_has_no_trust_script(self):
        c = self._cleanup_cmd()
        self.assertNotIn("--trust-script", c)

    def test_no_token_in_any_command(self):
        r, d, cmds = make(self.tmp, config="/c/c.toml")
        r.ensure_worktree()
        self.assertNotIn("GH_TOKEN", " ".join(" ".join(c) for c in cmds))


if __name__ == "__main__":
    unittest.main()


class RunnerWtBaseEnvTest(unittest.TestCase):
    """#185：建立 worktree 時把解析後的 base 以 WT_BASE 傳給 worktree-add.sh。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def _add(self, **kw):
        r, d, cmds = make(self.tmp, **kw)
        r.ensure_worktree()
        return [c for c in cmds if any("worktree-add.sh" in x for x in c)][0]

    def test_worktree_add_gets_wt_base(self):
        add = self._add(base="agent")
        self.assertEqual(add[0], "env")
        self.assertIn("WT_BASE=agent", add)

    def test_wt_base_coexists_with_other_env(self):
        add = self._add(base="agent", config="/c/c.toml")
        for e in ("WT_BASE=agent", "HERDR_TRACKS_CONFIG=/c/c.toml"):
            self.assertIn(e, add)
