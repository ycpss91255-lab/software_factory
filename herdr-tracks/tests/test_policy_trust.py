"""角色的信任寫入範圍（政策檔 [trust]，#180）。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

WS = "/w/proj_ws"
CTX = {"ws": WS}


class PolicyTrustTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def test_init_may_trust_ws_root_and_src(self):
        for p in (WS, WS + "/src"):
            self.assertEqual(policy.decide_trust(self.pol, "init", p, CTX)[0], "allow", p)

    def test_init_may_not_trust_other_paths(self):
        for p in (WS + "/worktree/238/layout", WS + "/.worktree/feat-1", "/w/other", WS + "/src/x"):
            self.assertEqual(policy.decide_trust(self.pol, "init", p, CTX)[0], "deny", p)

    def test_lead_may_trust_only_issue_slug_two_levels(self):
        for p in (WS + "/worktree/238/layout", WS + "/worktree/adr-0010/draft", WS + "/worktree/1073/review"):
            self.assertEqual(policy.decide_trust(self.pol, "lead", p, CTX)[0], "allow", p)
        for p in (WS, WS + "/src", WS + "/worktree", WS + "/worktree/238",          # 只有一層
                  WS + "/worktree/238/a/b",                                          # 三層
                  WS + "/worktree/../src", WS + "/worktree/238/..", WS + "/worktree/*/x",
                  WS + "/.worktree/feat-1",                                          # 舊結構不再可信任（寫入）
                  WS + "/other/238/a"):
            v, why = policy.decide_trust(self.pol, "lead", p, CTX)
            self.assertEqual(v, "deny", p)
            self.assertTrue(why)

    def test_lead_denied_message_names_the_expected_layout(self):
        _, why = policy.decide_trust(self.pol, "lead", WS + "/.worktree/feat-1", CTX)
        self.assertIn("worktree/<issue>/<slug>", why)

    def test_legacy_worktree_may_only_be_removed_never_written(self):
        legacy = WS + "/.worktree/feat-1"
        self.assertEqual(policy.decide_trust(self.pol, "lead", legacy, CTX, remove=True)[0], "allow")
        self.assertEqual(policy.decide_trust(self.pol, "lead", legacy, CTX, remove=False)[0], "deny")
        for p in (WS + "/.worktree", WS + "/.worktree/a/b", WS + "/src", WS):
            self.assertEqual(policy.decide_trust(self.pol, "lead", p, CTX, remove=True)[0], "deny", p)
        for r in ("init", "builder", "reviewer", "tester", "researcher", "coordinator", "admin", "supervisor"):
            self.assertEqual(policy.decide_trust(self.pol, r, legacy, CTX, remove=True)[0], "deny", r)

    def test_lead_remove_on_new_layout_allowed(self):
        self.assertEqual(policy.decide_trust(self.pol, "lead", WS + "/worktree/238/a", CTX, remove=True)[0], "allow")

    def test_other_roles_may_not_trust_anything(self):
        for r in ("coordinator", "builder", "tester", "reviewer", "researcher", "supervisor", "admin"):
            self.assertEqual(policy.decide_trust(self.pol, r, WS + "/worktree/238/a", CTX)[0], "deny", r)

    def test_unknown_role_denied(self):
        self.assertEqual(policy.decide_trust(self.pol, "nobody", WS, CTX)[0], "deny")

    def test_load_rejects_unknown_role_in_trust_table(self):
        p = os.path.join(tempfile.mkdtemp(), "p.toml")
        open(p, "w", encoding="utf-8").write('version = 1\n[trust]\nhacker = ["{ws}"]\n')
        with self.assertRaises(ValueError):
            policy.load(p)

    def test_load_rejects_unknown_role_in_trust_remove_table(self):
        p = os.path.join(tempfile.mkdtemp(), "p.toml")
        open(p, "w", encoding="utf-8").write('version = 1\n[trust_remove]\nhacker = ["{ws}"]\n')
        with self.assertRaises(ValueError):
            policy.load(p)

    def test_default_policy_declares_no_worktree_dir_placeholder(self):
        text = open(policy.DEFAULT, encoding="utf-8").read()
        self.assertNotIn("{worktree_dir}", text)
        self.assertIn("{ws}/worktree/*/*", text)

    def test_load_rejects_non_list_trust_entry(self):
        p = os.path.join(tempfile.mkdtemp(), "p.toml")
        open(p, "w", encoding="utf-8").write('version = 1\n[trust]\nlead = "{ws}"\n')
        with self.assertRaises(ValueError):
            policy.load(p)


if __name__ == "__main__":
    unittest.main()
