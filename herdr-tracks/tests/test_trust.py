import json
import os
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import trust  # noqa: E402

WS = "/w/proj_ws"
SUB = "/w/proj_ws/.worktree/feat-1"


def mkhome():
    d = _paths.tmpdir()
    return d


def write(home, rel, text):
    p = os.path.join(home, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


def bk(home):
    """寫入前備份的位置（#389：工作區內，不在設定檔旁）；測試放在臨時目錄下的 ws-backups。"""
    return os.path.join(home, "ws-backups")


def read(home, rel):
    with open(os.path.join(home, rel), encoding="utf-8") as f:
        return f.read()


CLAUDE = ".claude.json"
CODEX = ".codex/config.toml"
AGY = ".gemini/antigravity-cli/settings.json"


class StateTest(unittest.TestCase):
    def test_missing_files_are_untrusted(self):
        h = mkhome()
        for k in ("claude", "codex", "agy"):
            self.assertEqual(trust.state(k, h, WS), "untrusted")

    def test_claude_exact_and_parent(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {WS: {"hasTrustDialogAccepted": True}}}))
        self.assertEqual(trust.state("claude", h, WS), "trusted")
        self.assertEqual(trust.state("claude", h, SUB), "trusted")      # 上層有記錄

    def test_claude_false_flag_is_untrusted(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {WS: {"hasTrustDialogAccepted": False}}}))
        self.assertEqual(trust.state("claude", h, WS), "untrusted")

    def test_sibling_path_is_not_covered(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"projects": {"/w/proj": {"hasTrustDialogAccepted": True}}}))
        self.assertEqual(trust.state("claude", h, WS), "untrusted")     # 前綴相同但不是上層

    def test_codex_trusted(self):
        h = mkhome()
        write(h, CODEX, f'[projects."{WS}"]\ntrust_level = "trusted"\n')
        self.assertEqual(trust.state("codex", h, SUB), "trusted")

    def test_codex_untrusted_level(self):
        h = mkhome()
        write(h, CODEX, f'[projects."{WS}"]\ntrust_level = "untrusted"\n')
        self.assertEqual(trust.state("codex", h, WS), "untrusted")

    def test_agy_list(self):
        h = mkhome()
        write(h, AGY, json.dumps({"trustedWorkspaces": [WS]}))
        self.assertEqual(trust.state("agy", h, SUB), "trusted")

    def test_unreadable_config_is_unknown(self):
        h = mkhome()
        write(h, CLAUDE, "{not json")
        self.assertEqual(trust.state("claude", h, WS), "unknown")


class PlanTest(unittest.TestCase):
    def test_plan_lists_only_untrusted(self):
        h = mkhome()
        write(h, AGY, json.dumps({"trustedWorkspaces": [WS]}))
        p = trust.plan(h, WS, ["claude", "codex", "agy"])
        self.assertEqual([c["kind"] for c in p], ["claude", "codex"])
        for c in p:
            self.assertIn(WS, c["preview"])

    def test_plan_does_not_write(self):
        h = mkhome()
        trust.plan(h, WS, ["claude", "codex", "agy"])
        for rel in (CLAUDE, CODEX, AGY):
            self.assertFalse(os.path.exists(os.path.join(h, rel)))

    def test_unknown_kind_rejected(self):
        with self.assertRaises(ValueError):
            trust.plan(mkhome(), WS, ["gemini"])


class ApplyTest(unittest.TestCase):
    def test_apply_writes_and_backs_up_and_preserves(self):
        h = mkhome()
        write(h, CLAUDE, json.dumps({"theme": "dark", "projects": {"/other": {"x": 1}}}))
        write(h, CODEX, '[model]\nname = "m"\n')
        write(h, AGY, json.dumps({"statusLine": {"a": 1}, "trustedWorkspaces": ["/o"]}))
        before = {r: read(h, r) for r in (CLAUDE, CODEX, AGY)}
        res = trust.apply(h, trust.plan(h, WS, ["claude", "codex", "agy"]), stamp="T1", backup_dir=bk(h))
        self.assertEqual(len(res), 3)
        for r in (CLAUDE, CODEX, AGY):
            self.assertEqual(read(bk(h), os.path.basename(r) + ".bak-T1"), before[r])   # 備份是原檔，放在工作區內（#389）
            self.assertFalse(os.path.exists(os.path.join(h, r + ".bak-T1")))              # 不留在設定檔旁
        d = json.loads(read(h, CLAUDE))
        self.assertEqual(d["theme"], "dark")
        self.assertEqual(d["projects"]["/other"], {"x": 1})
        self.assertTrue(d["projects"][WS]["hasTrustDialogAccepted"])
        self.assertIn('[model]\nname = "m"', read(h, CODEX))
        self.assertIn(f'[projects."{WS}"]', read(h, CODEX))
        a = json.loads(read(h, AGY))
        self.assertEqual(a["trustedWorkspaces"], ["/o", WS])
        self.assertEqual(a["statusLine"], {"a": 1})
        for k in ("claude", "codex", "agy"):
            self.assertEqual(trust.state(k, h, SUB), "trusted")

    def test_apply_is_idempotent(self):
        h = mkhome()
        trust.apply(h, trust.plan(h, WS, ["claude", "codex", "agy"]), stamp="T1", backup_dir=bk(h))
        snap = {r: read(h, r) for r in (CLAUDE, CODEX, AGY)}
        self.assertEqual(trust.plan(h, WS, ["claude", "codex", "agy"]), [])
        trust.apply(h, trust.plan(h, WS, ["claude", "codex", "agy"]), stamp="T2", backup_dir=bk(h))
        self.assertEqual(snap, {r: read(h, r) for r in (CLAUDE, CODEX, AGY)})
        self.assertFalse(os.path.exists(os.path.join(bk(h), os.path.basename(CLAUDE) + ".bak-T2")))

    def test_new_files_have_no_backup(self):
        h = mkhome()
        trust.apply(h, trust.plan(h, WS, ["agy"]), stamp="T1", backup_dir=bk(h))
        self.assertFalse(os.path.exists(bk(h)))
        self.assertEqual(json.loads(read(h, AGY))["trustedWorkspaces"], [WS])

    def test_refuses_to_overwrite_unparseable_file(self):
        h = mkhome()
        write(h, CLAUDE, "{not json")
        with self.assertRaises(ValueError):
            trust.apply(h, trust.plan(h, WS, ["claude"]), stamp="T1", backup_dir=bk(h))
        self.assertEqual(read(h, CLAUDE), "{not json")

    def test_writes_no_token_like_content(self):
        h = mkhome()
        trust.apply(h, trust.plan(h, WS, ["claude", "codex", "agy"]), stamp="T1", backup_dir=bk(h))
        for r in (CLAUDE, CODEX, AGY):
            low = read(h, r).lower()
            self.assertNotIn("token", low)


class MainTest(unittest.TestCase):
    def test_default_is_dry_run(self):
        h = mkhome()
        out = []
        rc = trust.main(["--home", h, "--path", WS, "--kinds", "claude,agy"], out=out.append)
        self.assertEqual(rc, 0)
        self.assertTrue(any("dry-run" in o for o in out))
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_apply_flag_writes(self):
        h = mkhome()
        rc = trust.main(["--home", h, "--path", WS, "--ws", WS, "--kinds", "claude", "--apply"], out=lambda s: None)
        self.assertEqual(rc, 0)
        self.assertEqual(trust.state("claude", h, WS), "trusted")

    def test_apply_without_ws_is_refused(self):
        """沒有 --ws 就不知道工作區內的備份位置，拒絕寫入，不退回寫在家目錄（#389）。"""
        h = mkhome()
        out = []
        rc = trust.main(["--home", h, "--path", WS, "--kinds", "claude", "--apply"], out=out.append)
        self.assertEqual(rc, 2)
        self.assertIn("--ws", out[-1])
        self.assertFalse(os.path.exists(os.path.join(h, CLAUDE)))

    def test_relative_path_rejected(self):
        rc = trust.main(["--home", mkhome(), "--path", "rel/x", "--kinds", "claude"], out=lambda s: None)
        self.assertNotEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
