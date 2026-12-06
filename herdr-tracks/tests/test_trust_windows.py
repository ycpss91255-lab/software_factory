"""#198：trust.py 在 Windows 的輸出編碼與路徑 key 形式。測試全用臨時 HOME，不碰真實設定檔。"""
import json
import os
import subprocess
import sys
import unittest

import _paths  # noqa: F401  (#385: tmpdir 與測試隔離)

TOOLS = os.path.join(os.path.dirname(__file__), "..", "shared")
sys.path.insert(0, TOOLS)
import trust  # noqa: E402

WIN = "C:\\proj_ws\\.worktree\\feat-1"
WIN_SLASH = "C:/proj_ws/.worktree/feat-1"


def mkhome():
    return _paths.tmpdir()


def write(home, rel, text):
    p = os.path.join(home, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


def read(home, rel):
    with open(os.path.join(home, rel), encoding="utf-8") as f:
        return f.read()


class StdoutEncodingTest(unittest.TestCase):
    """cp950 的 stdout 印 ✓／✗ 會 UnicodeEncodeError（成功路徑也會）。"""

    def run_cli(self, args, enc="cp950"):
        env = dict(os.environ, PYTHONIOENCODING=enc)
        return subprocess.run([sys.executable, os.path.join(TOOLS, "trust.py")] + args,
                              capture_output=True, env=env)

    def test_all_trusted_success_path_does_not_crash_under_cp950(self):
        h = mkhome()
        write(h, ".claude.json", json.dumps({"projects": {"/w/p": {"hasTrustDialogAccepted": True}}}))
        write(h, ".codex/config.toml", '[projects."/w/p"]\ntrust_level = "trusted"\n')
        write(h, ".gemini/antigravity-cli/settings.json", json.dumps({"trustedWorkspaces": ["/w/p"]}))
        r = self.run_cli(["--path", "/w/p", "--home", h])
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        self.assertNotIn(b"UnicodeEncodeError", r.stderr)

    def test_error_path_does_not_crash_under_cp950(self):
        r = self.run_cli(["--path", "relative/path"])
        self.assertEqual(r.returncode, 2, r.stderr.decode("utf-8", "replace"))
        self.assertNotIn(b"UnicodeEncodeError", r.stderr)

    def test_output_is_utf8_even_when_stdout_is_cp950(self):
        h = mkhome()
        write(h, ".claude.json", json.dumps({"projects": {"/w/p": {"hasTrustDialogAccepted": True}}}))
        write(h, ".codex/config.toml", '[projects."/w/p"]\ntrust_level = "trusted"\n')
        write(h, ".gemini/antigravity-cli/settings.json", json.dumps({"trustedWorkspaces": ["/w/p"]}))
        r = self.run_cli(["--path", "/w/p", "--home", h])
        self.assertIn("✓".encode("utf-8"), r.stdout)


class ClaudeKeyFormTest(unittest.TestCase):
    def test_claude_key_written_in_forward_slash_form(self):
        h = mkhome()
        ch = trust.plan(h, WIN, ["claude"])
        trust.apply(h, ch, backup_dir=os.path.join(h, "ws-backups"))
        projects = json.loads(read(h, ".claude.json"))["projects"]
        self.assertIn(WIN_SLASH, projects)
        self.assertNotIn(WIN, projects)

    def test_preview_shows_forward_slash_key(self):
        ch = trust.plan(mkhome(), WIN, ["claude"])
        self.assertIn(WIN_SLASH, ch[0]["preview"])

    def test_codex_and_agy_keep_original_escaping(self):
        h = mkhome()
        trust.apply(h, trust.plan(h, WIN, ["codex", "agy"]), backup_dir=os.path.join(h, "ws-backups"))
        self.assertIn('[projects."C:\\\\proj_ws\\\\.worktree\\\\feat-1"]', read(h, ".codex/config.toml"))
        self.assertEqual(json.loads(read(h, ".gemini/antigravity-cli/settings.json"))["trustedWorkspaces"], [WIN])

    def test_posix_path_unchanged(self):
        h = mkhome()
        trust.apply(h, trust.plan(h, "/w/proj_ws", ["claude"]), backup_dir=os.path.join(h, "ws-backups"))
        self.assertIn("/w/proj_ws", json.loads(read(h, ".claude.json"))["projects"])


class WindowsPathMatchTest(unittest.TestCase):
    def test_slash_backslash_and_case_are_the_same_path(self):
        h = mkhome()
        write(h, ".claude.json", json.dumps({"projects": {"C:/Proj_WS/.worktree/Feat-1": {"hasTrustDialogAccepted": True}}}))
        self.assertEqual(trust.state("claude", h, "c:\\proj_ws\\.worktree\\feat-1", strict=True), "trusted")
        self.assertEqual(trust.state("claude", h, "C:/proj_ws/.worktree/feat-1", strict=True), "trusted")

    def test_existing_backslash_key_counts_as_trusted_and_is_idempotent(self):
        h = mkhome()
        write(h, ".claude.json", json.dumps({"projects": {WIN: {"hasTrustDialogAccepted": True}}}))
        self.assertEqual(trust.plan(h, WIN_SLASH, ["claude"]), [])

    def test_posix_paths_stay_case_sensitive(self):
        h = mkhome()
        write(h, ".claude.json", json.dumps({"projects": {"/w/Proj": {"hasTrustDialogAccepted": True}}}))
        self.assertEqual(trust.state("claude", h, "/w/proj", strict=True), "untrusted")

    def test_remove_handles_either_key_form(self):
        h = mkhome()
        write(h, ".claude.json", json.dumps({"projects": {WIN: {"hasTrustDialogAccepted": True}}}))
        done = trust.unapply(h, WIN_SLASH, ["claude"], stamp="t", backup_dir=os.path.join(h, "ws-backups"))
        self.assertEqual(len(done), 1)
        self.assertNotIn(WIN, json.loads(read(h, ".claude.json")).get("projects", {}))

    def test_apply_twice_makes_no_new_backup(self):
        h = mkhome()
        trust.apply(h, trust.plan(h, WIN, ["claude"]), stamp="a", backup_dir=os.path.join(h, "ws-backups"))
        self.assertEqual(trust.plan(h, WIN, ["claude"]), [])


if __name__ == "__main__":
    unittest.main()
