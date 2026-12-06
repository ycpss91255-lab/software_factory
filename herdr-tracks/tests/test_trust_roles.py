"""trust.py 依角色分權（#180）：init 信任工作區根與 src；lead 只管自己 worktree；其他角色不可寫。全部用臨時 HOME。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import trust  # noqa: E402
from test_trust import AGY, CLAUDE, mkhome, read, write  # noqa: E402


class TrustMainRoleTest(unittest.TestCase):
    def setUp(self):
        self.ws = os.path.join(_paths.tmpdir(), "proj_ws")   # 寫入前備份放在 <ws>/.herdr-tracks/backups（#389），ws 要可寫

    def run_main(self, argv):
        out = []
        rc = trust.main(argv, out=out.append)
        return rc, "\n".join(out)

    def test_lead_writes_worktree_and_backs_up(self):
        """lead 只為 agy 寫 worktree 信任（claude、codex 由 src 涵蓋，#389）；備份放工作區內，不在家目錄。"""
        h = mkhome()
        write(h, AGY, json.dumps({"theme": "x"}))
        rc, _ = self.run_main(["--path", self.ws + "/worktree/1/feat", "--role", "lead", "--ws", self.ws, "--home", h, "--apply"])
        self.assertEqual(rc, 0)
        d = json.loads(read(h, AGY))
        self.assertIn(self.ws + "/worktree/1/feat", d["trustedWorkspaces"])
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))
        self.assertTrue([f for f in os.listdir(trust.backup_dir(self.ws)) if f.startswith("settings.json.bak-")])
        self.assertFalse([f for f in os.listdir(os.path.dirname(os.path.join(h, AGY))) if ".bak-" in f])

    def test_lead_denied_for_src_and_ws_root_and_writes_nothing(self):
        for p in (self.ws + "/src", self.ws):
            h = mkhome()
            rc, msg = self.run_main(["--path", p, "--role", "lead", "--ws", self.ws, "--home", h, "--apply"])
            self.assertEqual(rc, 2, p)
            self.assertIn("lead", msg)
            self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)), p)

    def test_lead_without_ws_is_refused(self):
        h = mkhome()
        rc, _ = self.run_main(["--path", self.ws + "/worktree/1/feat", "--role", "lead", "--home", h, "--apply"])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_other_roles_refused(self):
        for r in ("builder", "tester", "reviewer", "researcher", "coordinator", "bogus"):
            h = mkhome()
            rc, _ = self.run_main(["--path", self.ws + "/worktree/1/feat", "--role", r, "--ws", self.ws, "--home", h, "--apply"])
            self.assertEqual(rc, 2, r)
            self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)), r)

    def test_init_may_trust_src_and_ws_root(self):
        h = mkhome()
        for p in (self.ws, self.ws + "/src"):
            rc, _ = self.run_main(["--path", p, "--role", "init", "--ws", self.ws, "--home", h, "--apply"])
            self.assertEqual(rc, 0, p)
        projs = json.loads(read(h, CLAUDE))["projects"]
        self.assertIn(self.ws, projs)
        self.assertIn(self.ws + "/src", projs)

    def test_init_denied_outside_ws_scope(self):
        h = mkhome()
        rc, _ = self.run_main(["--path", "/w/other", "--role", "init", "--ws", self.ws, "--home", h, "--apply"])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_init_dry_run_by_default(self):
        h = mkhome()
        rc, msg = self.run_main(["--path", self.ws + "/src", "--role", "init", "--ws", self.ws, "--home", h])
        self.assertEqual(rc, 0)
        self.assertIn("dry-run", msg)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_legacy_call_without_role_still_works_as_init(self):
        """沒給 --role 仍視為 owner（不限路徑），但寫入要 --ws 決定工作區內的備份位置（#389）。"""
        h = mkhome()
        rc, _ = self.run_main(["--path", self.ws, "--home", h, "--apply"])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))
        rc, _ = self.run_main(["--path", self.ws, "--ws", self.ws, "--home", h, "--apply"])
        self.assertEqual(rc, 0)

    def test_lead_remove_allowed_on_worktree_denied_on_src(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {self.ws + "/worktree/1/feat": {"hasTrustDialogAccepted": True},
                                                  self.ws + "/src": {"hasTrustDialogAccepted": True}}}))
        rc, _ = self.run_main(["--path", self.ws + "/src", "--role", "lead", "--ws", self.ws, "--home", h, "--remove", "--apply"])
        self.assertEqual(rc, 2)
        self.assertIn(self.ws + "/src", json.loads(read(h, CLAUDE))["projects"])
        rc, _ = self.run_main(["--path", self.ws + "/worktree/1/feat", "--role", "lead", "--ws", self.ws, "--home", h, "--remove", "--apply"])
        self.assertEqual(rc, 0)
        projs = json.loads(read(h, CLAUDE))["projects"]
        self.assertNotIn(self.ws + "/worktree/1/feat", projs)
        self.assertIn(self.ws + "/src", projs)

    def test_lead_refuses_to_write_legacy_worktree_but_may_remove_it(self):
        h = mkhome()
        legacy = self.ws + "/.worktree/feat-1"
        rc, msg = self.run_main(["--path", legacy, "--role", "lead", "--ws", self.ws, "--home", h, "--apply"])
        self.assertEqual(rc, 2)
        self.assertIn("worktree/<issue>/<slug>", msg)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))
        write(h, CLAUDE, json.dumps({"projects": {legacy: {"hasTrustDialogAccepted": True}}}))
        rc, _ = self.run_main(["--path", legacy, "--role", "lead", "--ws", self.ws, "--home", h, "--remove", "--apply"])
        self.assertEqual(rc, 0)
        self.assertNotIn(legacy, json.loads(read(h, CLAUDE))["projects"])

    def test_lead_refuses_one_level_and_three_level_paths(self):
        for p in (self.ws + "/worktree/1", self.ws + "/worktree/1/a/b"):
            h = mkhome()
            rc, _ = self.run_main(["--path", p, "--role", "lead", "--ws", self.ws, "--home", h, "--apply"])
            self.assertEqual(rc, 2, p)
            self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)), p)

    def test_auto_config_implies_lead_and_refuses_src(self):
        h = mkhome()
        d = _paths.tmpdir()
        c = os.path.join(d, "c.toml")
        open(c, "w", encoding="utf-8").write(f'[workspace]\nws_dir = "{self.ws}"\n[trust]\nauto_worktrees = true\n')
        rc, _ = self.run_main(["--path", self.ws + "/src", "--auto-config", c, "--home", h])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))
        rc, _ = self.run_main(["--path", self.ws + "/worktree/1/feat", "--auto-config", c, "--home", h])
        self.assertEqual(rc, 0)

    def test_default_roots_is_ws_dir(self):
        d = _paths.tmpdir()
        c = os.path.join(d, "c.toml")
        open(c, "w", encoding="utf-8").write(f'[workspace]\nws_dir = "{self.ws}"\n[trust]\nauto_worktrees = true\n')
        auto, roots, _ = trust._auto_settings(c)
        self.assertTrue(auto)
        self.assertEqual(roots, [self.ws])


if __name__ == "__main__":
    unittest.main()
