"""trust.py 依角色分權（#180）：init 信任工作區根與 src；lead 只管自己 worktree；其他角色不可寫。全部用臨時 HOME。"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import trust  # noqa: E402
from test_trust import CLAUDE, mkhome, read, write  # noqa: E402

WS = "/w/proj_ws"


class TrustMainRoleTest(unittest.TestCase):
    def run_main(self, argv):
        out = []
        rc = trust.main(argv, out=out.append)
        return rc, "\n".join(out)

    def test_lead_writes_worktree_and_backs_up(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"theme": "x"}))
        rc, _ = self.run_main(["--path", WS + "/.worktree/feat-1", "--role", "lead", "--ws", WS, "--home", h, "--apply"])
        self.assertEqual(rc, 0)
        d = json.loads(read(h, CLAUDE))
        self.assertTrue(d["projects"][WS + "/.worktree/feat-1"]["hasTrustDialogAccepted"])
        self.assertTrue([f for f in os.listdir(h) if f.startswith(".claude.json.bak-")])

    def test_lead_denied_for_src_and_ws_root_and_writes_nothing(self):
        for p in (WS + "/src", WS):
            h = mkhome()
            rc, msg = self.run_main(["--path", p, "--role", "lead", "--ws", WS, "--home", h, "--apply"])
            self.assertEqual(rc, 2, p)
            self.assertIn("lead", msg)
            self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)), p)

    def test_lead_without_ws_is_refused(self):
        h = mkhome()
        rc, _ = self.run_main(["--path", WS + "/.worktree/feat-1", "--role", "lead", "--home", h, "--apply"])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_other_roles_refused(self):
        for r in ("builder", "tester", "reviewer", "researcher", "coordinator", "bogus"):
            h = mkhome()
            rc, _ = self.run_main(["--path", WS + "/.worktree/feat-1", "--role", r, "--ws", WS, "--home", h, "--apply"])
            self.assertEqual(rc, 2, r)
            self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)), r)

    def test_init_may_trust_src_and_ws_root(self):
        h = mkhome()
        for p in (WS, WS + "/src"):
            rc, _ = self.run_main(["--path", p, "--role", "init", "--ws", WS, "--home", h, "--apply"])
            self.assertEqual(rc, 0, p)
        projs = json.loads(read(h, CLAUDE))["projects"]
        self.assertIn(WS, projs)
        self.assertIn(WS + "/src", projs)

    def test_init_denied_outside_ws_scope(self):
        h = mkhome()
        rc, _ = self.run_main(["--path", "/w/other", "--role", "init", "--ws", WS, "--home", h, "--apply"])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_init_dry_run_by_default(self):
        h = mkhome()
        rc, msg = self.run_main(["--path", WS + "/src", "--role", "init", "--ws", WS, "--home", h])
        self.assertEqual(rc, 0)
        self.assertIn("dry-run", msg)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_legacy_call_without_role_still_works_as_init(self):
        h = mkhome()
        rc, _ = self.run_main(["--path", WS, "--home", h, "--apply"])
        self.assertEqual(rc, 0)

    def test_lead_remove_allowed_on_worktree_denied_on_src(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {WS + "/.worktree/feat-1": {"hasTrustDialogAccepted": True},
                                                  WS + "/src": {"hasTrustDialogAccepted": True}}}))
        rc, _ = self.run_main(["--path", WS + "/src", "--role", "lead", "--ws", WS, "--home", h, "--remove", "--apply"])
        self.assertEqual(rc, 2)
        self.assertIn(WS + "/src", json.loads(read(h, CLAUDE))["projects"])
        rc, _ = self.run_main(["--path", WS + "/.worktree/feat-1", "--role", "lead", "--ws", WS, "--home", h, "--remove", "--apply"])
        self.assertEqual(rc, 0)
        projs = json.loads(read(h, CLAUDE))["projects"]
        self.assertNotIn(WS + "/.worktree/feat-1", projs)
        self.assertIn(WS + "/src", projs)

    def test_auto_config_implies_lead_and_refuses_src(self):
        h = mkhome()
        d = tempfile.mkdtemp()
        c = os.path.join(d, "c.toml")
        open(c, "w", encoding="utf-8").write(f'[workspace]\nws_dir = "{WS}"\n[trust]\nauto_worktrees = true\n')
        rc, _ = self.run_main(["--path", WS + "/src", "--auto-config", c, "--home", h])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))
        rc, _ = self.run_main(["--path", WS + "/.worktree/feat-1", "--auto-config", c, "--home", h])
        self.assertEqual(rc, 0)

    def test_default_roots_is_ws_dir(self):
        d = tempfile.mkdtemp()
        c = os.path.join(d, "c.toml")
        open(c, "w", encoding="utf-8").write(f'[workspace]\nws_dir = "{WS}"\n[trust]\nauto_worktrees = true\n')
        auto, roots, _ = trust._auto_settings(c)
        self.assertTrue(auto)
        self.assertEqual(roots, [WS])


if __name__ == "__main__":
    unittest.main()
