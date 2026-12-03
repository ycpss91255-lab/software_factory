"""角色的信任寫入範圍（政策檔 [trust]，#180）。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

WS = "/w/proj_ws"
CTX = {"ws": WS, "worktree_dir": ".worktree"}


class PolicyTrustTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def test_init_may_trust_ws_root_and_src(self):
        for p in (WS, WS + "/src"):
            self.assertEqual(policy.decide_trust(self.pol, "init", p, CTX)[0], "allow", p)

    def test_init_may_not_trust_other_paths(self):
        for p in (WS + "/.worktree/feat-1", "/w/other", WS + "/src/x"):
            self.assertEqual(policy.decide_trust(self.pol, "init", p, CTX)[0], "deny", p)

    def test_lead_may_trust_only_direct_worktree_children(self):
        self.assertEqual(policy.decide_trust(self.pol, "lead", WS + "/.worktree/feat-1", CTX)[0], "allow")
        for p in (WS, WS + "/src", WS + "/.worktree", WS + "/.worktree/a/b", WS + "/.worktree/../src"):
            v, why = policy.decide_trust(self.pol, "lead", p, CTX)
            self.assertEqual(v, "deny", p)
            self.assertTrue(why)

    def test_other_roles_may_not_trust_anything(self):
        for r in ("coordinator", "builder", "tester", "reviewer", "researcher", "supervisor", "admin"):
            self.assertEqual(policy.decide_trust(self.pol, r, WS + "/.worktree/feat-1", CTX)[0], "deny", r)

    def test_unknown_role_denied(self):
        self.assertEqual(policy.decide_trust(self.pol, "nobody", WS, CTX)[0], "deny")

    def test_load_rejects_unknown_role_in_trust_table(self):
        p = os.path.join(tempfile.mkdtemp(), "p.toml")
        open(p, "w", encoding="utf-8").write('version = 1\n[trust]\nhacker = ["{ws}"]\n')
        with self.assertRaises(ValueError):
            policy.load(p)

    def test_load_rejects_non_list_trust_entry(self):
        p = os.path.join(tempfile.mkdtemp(), "p.toml")
        open(p, "w", encoding="utf-8").write('version = 1\n[trust]\nlead = "{ws}"\n')
        with self.assertRaises(ValueError):
            policy.load(p)


if __name__ == "__main__":
    unittest.main()
