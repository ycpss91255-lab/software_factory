"""信任範圍（#389）：全域信任只寫 <ws> 與 <ws>/src，記在 init.json，預檢比對；寫入前的備份放工作區內。

實測（#389，codex-cli 0.173.0，拋棄式 CODEX_HOME）：codex 與 claude 一樣以 git repo 根為信任單位，信任 src 即涵蓋其
linked worktree，所以這兩個 CLI 不再逐一寫入 worktree。agy 無法在不碰真實全域狀態下實測（登入畫面先於信任提示，
設定目錄只能靠覆寫 HOME 搬移），維持逐一寫入 worktree、清理時移除。全部用臨時 HOME 與臨時 ws，不碰真實設定檔。"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from init_helpers import WsCase, complete_marker, init  # noqa: E402
import init_contract  # noqa: E402
import preflight  # noqa: E402
import test_preflight as tp  # noqa: E402
import trust  # noqa: E402

CLAUDE = ".claude.json"
CODEX = os.path.join(".codex", "config.toml")
AGY = os.path.join(".gemini", "antigravity-cli", "settings.json")


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def baks(root):
    """root 底下所有 .bak-* 檔（相對路徑）。"""
    out = []
    for base, _, files in os.walk(root):
        out += [os.path.relpath(os.path.join(base, f), root) for f in files if ".bak-" in f]
    return sorted(out)


class InitTrustScopeTest(WsCase):
    def run_init(self, **kw):
        return init.run(self.ws, home=self.home, only=["trust"], **kw)

    def seed_home(self):
        write(os.path.join(self.home, CLAUDE), json.dumps({"projects": {}}))
        write(os.path.join(self.home, CODEX), 'model = "x"\n')
        write(os.path.join(self.home, AGY), json.dumps({"trustedWorkspaces": []}))

    def test_backups_go_into_the_workspace_not_home(self):
        self.seed_home()
        self.run_init(dry_run=False, consent=True)
        self.assertEqual(baks(self.home), [], "寫入前的備份不得留在家目錄")
        self.assertEqual(len(baks(os.path.join(self.ws, ".herdr-tracks", "backups"))), 3)

    def test_marker_records_the_trusted_paths(self):
        self.run_init(dry_run=False, consent=True)
        entry = init_contract.load_marker(self.ws)["items"]["trust"]
        self.assertEqual(entry["state"], "done")
        self.assertEqual(entry.get("paths"), [self.ws, os.path.join(self.ws, "src")])

    def test_stray_worktree_record_makes_init_a_conflict(self):
        wt = os.path.join(self.ws, "worktree", "7", "demo")
        write(os.path.join(self.home, CLAUDE), json.dumps({"projects": {wt: {"hasTrustDialogAccepted": True}}}))
        row = [r for r in self.run_init(dry_run=False, consent=True)["items"] if r["name"] == "trust"][0]
        self.assertEqual(row["state"], "conflict")
        self.assertIn(wt, row["detail"])


class LeadWorktreeKindsTest(unittest.TestCase):
    """lead 角色寫 worktree 信任：claude／codex 由 src 涵蓋，不寫；只有 agy 逐一寫入。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.ws = os.path.join(self.tmp, "demo_ws")
        os.makedirs(self.home)
        os.makedirs(self.ws)

    def test_lead_writes_only_agy_for_a_worktree(self):
        wt = os.path.join(self.ws, "worktree", "7", "demo")
        out = []
        rc = trust.main(["--path", wt, "--role", "lead", "--ws", self.ws, "--home", self.home, "--apply"], out=out.append)
        self.assertEqual(rc, 0, out)
        self.assertEqual(trust.state("agy", self.home, wt, strict=True), "trusted")
        self.assertEqual(trust.state("claude", self.home, wt, strict=True), "untrusted")
        self.assertEqual(trust.state("codex", self.home, wt, strict=True), "untrusted")

    def test_lead_cli_backups_go_into_the_workspace(self):
        wt = os.path.join(self.ws, "worktree", "7", "demo")
        write(os.path.join(self.home, AGY), json.dumps({"trustedWorkspaces": []}))
        rc = trust.main(["--path", wt, "--role", "lead", "--ws", self.ws, "--home", self.home, "--apply"], out=lambda *_: None)
        self.assertEqual(rc, 0)
        self.assertEqual(trust.state("agy", self.home, wt, strict=True), "trusted")
        self.assertEqual(trust.state("claude", self.home, wt, strict=True), "untrusted")
        self.assertEqual(baks(self.home), [])
        self.assertEqual(len(baks(os.path.join(self.ws, ".herdr-tracks", "backups"))), 1)


class PreflightTrustScopeTest(unittest.TestCase):
    """預檢比對：全域須有 <ws> 與 <ws>/src、不得有該工作區多餘的紀錄、init.json 須記錄這兩筆。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.ws = os.path.join(self.tmp, "demo_ws")
        self.src = os.path.join(self.ws, "src")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(self.home)
        os.makedirs(self.ws)
        complete_marker(self.ws)
        m = init_contract.marker_path(self.ws)
        with open(m, encoding="utf-8") as f:
            d = json.load(f)
        d["items"]["trust"]["paths"] = [self.ws, self.src]
        with open(m, "w", encoding="utf-8") as f:
            json.dump(d, f)

    def trust_all(self, claude=(), codex=(), agy=()):
        base = [self.ws, self.src]
        write(os.path.join(self.home, CLAUDE),
              json.dumps({"projects": {p: {"hasTrustDialogAccepted": True} for p in base + list(claude)}}))
        write(os.path.join(self.home, CODEX),
              "".join(f'[projects."{p}"]\ntrust_level = "trusted"\n\n' for p in base + list(codex)))
        write(os.path.join(self.home, AGY), json.dumps({"trustedWorkspaces": base + list(agy)}))

    def rows(self):
        cfg = {"roles": {"coding": "claude", "review": "codex", "test": "agy"}, "workspace": {"ws_dir": self.ws},
               "trust": {"auto_worktrees": True}}
        old = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        try:
            rows = preflight.collect(cfg, run=tp.fake_run(), which=lambda c: "/bin/" + c)
        finally:
            os.environ["HOME"] = old
        return [r for r in rows if "信任" in r[1]]

    def failed(self):
        return [r for r in self.rows() if not r[0]]

    def test_clean_scope_passes(self):
        self.trust_all(agy=[self.wt])         # agy 逐一寫入 worktree 是允許的
        self.assertEqual(self.failed(), [])

    def test_manual_claude_worktree_record_fails(self):
        self.trust_all(claude=[self.wt])
        bad = self.failed()
        self.assertTrue(any("claude" in r[1] and self.wt in r[2] for r in bad), bad)

    def test_legacy_codex_worktree_record_fails(self):
        legacy = os.path.join(self.ws, ".worktree", "feat-7")
        self.trust_all(codex=[legacy])
        bad = self.failed()
        self.assertTrue(any("codex" in r[1] and legacy in r[2] for r in bad), bad)

    def test_agy_record_outside_worktree_layout_fails(self):
        other = os.path.join(self.ws, ".box")
        self.trust_all(agy=[other])
        bad = self.failed()
        self.assertTrue(any("agy" in r[1] and other in r[2] for r in bad), bad)

    def test_missing_src_record_fails(self):
        self.trust_all()
        with open(os.path.join(self.home, CLAUDE), encoding="utf-8") as f:
            d = json.load(f)
        del d["projects"][self.src]
        write(os.path.join(self.home, CLAUDE), json.dumps(d))
        self.assertTrue(any("claude" in r[1] for r in self.failed()))

    def test_deleted_marker_record_fails(self):
        self.trust_all()
        m = init_contract.marker_path(self.ws)
        with open(m, encoding="utf-8") as f:
            d = json.load(f)
        del d["items"]["trust"]["paths"]
        with open(m, "w", encoding="utf-8") as f:
            json.dump(d, f)
        bad = self.failed()
        self.assertTrue(any("init.json" in r[1] or "init.json" in r[2] for r in bad), bad)

    def test_worktree_root_row_does_not_ask_repo_scoped_kinds_for_auto_worktrees(self):
        self.trust_all()
        bad = [r for r in self.failed() if "worktree" in r[1]]
        self.assertFalse(any("claude" in r[1] or "codex" in r[1] for r in bad), bad)


if __name__ == "__main__":
    unittest.main()
