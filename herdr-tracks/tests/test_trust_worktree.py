import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import trust  # noqa: E402
from test_trust import AGY, CLAUDE, CODEX, mkhome, read, write  # noqa: E402

WS = "/w/proj_ws"
WT = "/w/proj_ws/.worktree/feat-1"
WT2 = "/w/proj_ws/.worktree/feat-2"


class StrictTest(unittest.TestCase):
    def test_parent_record_is_not_trust_in_strict_mode(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        self.assertEqual(trust.state("claude", h, WT), "trusted")                   # 舊行為（非嚴格）不變
        self.assertEqual(trust.state("claude", h, WT, strict=True), "untrusted")    # 嚴格：只認路徑本身

    def test_exact_record_is_trusted_in_strict_mode(self):
        h = mkhome()
        write(h, AGY, json.dumps({"trustedWorkspaces": [WT]}))
        self.assertEqual(trust.state("agy", h, WT, strict=True), "trusted")

    def test_plan_writes_worktree_even_if_parent_trusted(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        p = trust.plan(h, WT, ["claude"])
        self.assertEqual([c["kind"] for c in p], ["claude"])


class RemoveTest(unittest.TestCase):
    def test_remove_claude_keeps_other_fields_and_backs_up(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"theme": "x", "projects": {
            WT: {"hasTrustDialogAccepted": True, "history": [1]}, WT2: {"hasTrustDialogAccepted": True}}}))
        done = trust.unapply(h, WT, ["claude"], stamp="S1")
        self.assertEqual(done, [os.path.join(h, CLAUDE)])
        d = json.loads(read(h, CLAUDE))
        self.assertEqual(d["theme"], "x")
        self.assertNotIn("hasTrustDialogAccepted", d["projects"][WT])
        self.assertEqual(d["projects"][WT]["history"], [1])
        self.assertTrue(d["projects"][WT2]["hasTrustDialogAccepted"])
        self.assertTrue(os.path.exists(os.path.join(h, CLAUDE + ".bak-S1")))

    def test_remove_claude_drops_empty_entry(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {WT: {"hasTrustDialogAccepted": True}}}))
        trust.unapply(h, WT, ["claude"], stamp="S")
        self.assertNotIn(WT, json.loads(read(h, CLAUDE))["projects"])

    def test_remove_codex_block_only_for_that_path(self):
        h = mkhome()
        write(h, CODEX, f'model = "m"\n\n[projects."{WT}"]\ntrust_level = "trusted"\n\n[projects."{WT2}"]\ntrust_level = "trusted"\n')
        trust.unapply(h, WT, ["codex"], stamp="S")
        text = read(h, CODEX)
        self.assertNotIn(WT + '"', text)
        self.assertIn(WT2, text)
        self.assertIn('model = "m"', text)

    def test_remove_agy_entry(self):
        h = mkhome()
        write(h, AGY, json.dumps({"trustedWorkspaces": [WT, WT2], "k": 1}))
        trust.unapply(h, WT, ["agy"], stamp="S")
        d = json.loads(read(h, AGY))
        self.assertEqual(d["trustedWorkspaces"], [WT2])
        self.assertEqual(d["k"], 1)

    def test_remove_does_not_touch_parent_record(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        self.assertEqual(trust.unapply(h, WT, ["claude"], stamp="S"), [])
        self.assertTrue(json.loads(read(h, CLAUDE))["projects"][WS]["hasTrustDialogAccepted"])
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE + ".bak-S")))

    def test_remove_unparseable_is_refused(self):
        h = mkhome()
        write(h, CLAUDE, "{not json")
        with self.assertRaises(ValueError):
            trust.unapply(h, WT, ["claude"], stamp="S")
        self.assertEqual(read(h, CLAUDE), "{not json")


class AutoWorktreeTest(unittest.TestCase):
    def cfg(self, text):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "cfg.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def run_main(self, args):
        out = []
        rc = trust.main(args, out=out.append)
        return rc, "\n".join(out)

    def test_default_off_writes_nothing_and_hints(self):
        h = mkhome()
        c = self.cfg(f'[workspace]\nws_dir = "{WS}"\n')
        rc, out = self.run_main(["--path", WT, "--home", h, "--auto-config", c])
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))
        self.assertIn("auto_worktrees", out)

    def test_on_writes_for_path_under_root(self):
        h = mkhome()
        c = self.cfg(f'[workspace]\nws_dir = "{WS}"\n[trust]\nauto_worktrees = true\n')
        rc, _ = self.run_main(["--path", WT, "--home", h, "--auto-config", c])
        self.assertEqual(rc, 0)
        self.assertEqual(trust.state("claude", h, WT, strict=True), "trusted")
        self.assertEqual(trust.state("agy", h, WT, strict=True), "trusted")

    def test_on_rejects_path_outside_roots(self):
        h = mkhome()
        c = self.cfg(f'[workspace]\nws_dir = "{WS}"\n[trust]\nauto_worktrees = true\n')
        rc, out = self.run_main(["--path", "/elsewhere/x", "--home", h, "--auto-config", c])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_dotdot_escape_rejected(self):
        h = mkhome()
        c = self.cfg(f'[workspace]\nws_dir = "{WS}"\n[trust]\nauto_worktrees = true\n')
        rc, _ = self.run_main(["--path", WS + "/.worktree/../src", "--home", h, "--auto-config", c])
        self.assertEqual(rc, 2)

    def test_custom_roots_and_kinds(self):
        h = mkhome()
        c = self.cfg('[workspace]\nws_dir = "/r"\nworktree_dir = "wt"\n[trust]\nauto_worktrees = true\nroots = ["/r/wt"]\nkinds = ["claude"]\n')
        rc, _ = self.run_main(["--path", "/r/wt/a", "--home", h, "--auto-config", c])
        self.assertEqual(rc, 0)
        self.assertEqual(trust.state("claude", h, "/r/wt/a", strict=True), "trusted")
        self.assertFalse(os.path.exists(os.path.join(h, ".codex")))

    def test_remove_flag_dry_run_then_apply(self):
        h = mkhome()
        write(h, AGY, json.dumps({"trustedWorkspaces": [WT]}))
        rc, out = self.run_main(["--path", WT, "--home", h, "--remove", "--kinds", "agy"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(read(h, AGY))["trustedWorkspaces"], [WT])
        rc, _ = self.run_main(["--path", WT, "--home", h, "--remove", "--kinds", "agy", "--apply"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(read(h, AGY))["trustedWorkspaces"], [])


if __name__ == "__main__":
    unittest.main()
