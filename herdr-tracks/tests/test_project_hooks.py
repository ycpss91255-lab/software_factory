"""#402：必要的 Claude Code hook 由 repo 的 .claude/settings.json 提供；預檢只看專案設定，不看全域。"""
import json
import os
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import preflight  # noqa: E402

HOOK = "必要 hook：gh_explicit_account.py"
PATH = "必要 hook 路徑：gh_explicit_account.py"
DUP = "必要 hook：gh_explicit_account.py 全域重複註冊（警告）"
GOOD = 'python3 -I "$CLAUDE_PROJECT_DIR"/herdr-tracks/hooks/gh_explicit_account.py'


def settings_json(command, event="PreToolUse", matcher="Bash"):
    return {"hooks": {event: [{"matcher": matcher, "hooks": [{"type": "command", "command": command}]}]}}


class ProjectHooksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.src = os.path.join(self.tmp, "ws", "src")
        os.makedirs(os.path.join(self.src, "herdr-tracks", "hooks"))
        with open(os.path.join(self.src, "herdr-tracks", "hooks", "gh_explicit_account.py"), "w") as f:
            f.write("")
        self.glob = os.path.join(self.tmp, "global.json")

    def project(self, data):
        os.makedirs(os.path.join(self.src, ".claude"), exist_ok=True)
        with open(os.path.join(self.src, ".claude", "settings.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def global_(self, command):
        with open(self.glob, "w", encoding="utf-8") as f:
            json.dump(settings_json(command), f)

    def rows(self, src=None):
        out = []
        preflight.check_policy(lambda *r: out.append(r), {}, src=src or self.src, global_files=[self.glob])
        return {r[1]: r for r in out}

    def test_project_hook_with_repo_relative_path_passes(self):
        self.project(settings_json(GOOD))
        r = self.rows()
        self.assertTrue(r[HOOK][0], r[HOOK])
        self.assertTrue(r[PATH][0], r[PATH])
        self.assertNotIn(DUP, r)

    def test_project_missing_hook_fails(self):
        self.project(settings_json("echo other"))
        r = self.rows()
        self.assertFalse(r[HOOK][0])
        self.assertIn(".claude/settings.json", r[HOOK][3])

    def test_global_only_fails(self):
        self.global_(GOOD)
        r = self.rows()
        self.assertFalse(r[HOOK][0])
        self.assertFalse(r[PATH][0])

    def test_hook_path_outside_repo_fails(self):
        self.project(settings_json("python3 -I /elsewhere/herdr-tracks/hooks/gh_explicit_account.py"))
        r = self.rows()
        self.assertFalse(r[PATH][0])
        self.assertIn("CLAUDE_PROJECT_DIR", r[PATH][3])

    def test_hook_path_escaping_repo_via_dotdot_fails(self):
        other = os.path.join(self.tmp, "other", "herdr-tracks", "hooks")
        os.makedirs(other)
        open(os.path.join(other, "gh_explicit_account.py"), "w").close()
        self.project(settings_json('python3 -I "$CLAUDE_PROJECT_DIR"/../../other/herdr-tracks/hooks/gh_explicit_account.py'))
        self.assertFalse(self.rows()[PATH][0])

    def test_hook_file_missing_fails(self):
        os.unlink(os.path.join(self.src, "herdr-tracks", "hooks", "gh_explicit_account.py"))
        self.project(settings_json(GOOD))
        r = self.rows()
        self.assertFalse(r[PATH][0])
        self.assertIn("不存在", r[PATH][2])

    def test_hook_under_other_event_fails(self):
        self.project(settings_json(GOOD, event="PostToolUse"))
        self.assertFalse(self.rows()[PATH][0])

    def test_hook_with_non_bash_matcher_fails(self):
        self.project(settings_json(GOOD, matcher="Edit"))
        self.assertFalse(self.rows()[PATH][0])

    def test_broken_project_json_fails(self):
        os.makedirs(os.path.join(self.src, ".claude"))
        with open(os.path.join(self.src, ".claude", "settings.json"), "w") as f:
            f.write("{not json")
        self.assertFalse(self.rows()[PATH][0])

    def test_global_and_project_both_registered_warns(self):
        self.project(settings_json(GOOD))
        self.global_("python3 -I /x/herdr-tracks/hooks/gh_explicit_account.py")
        r = self.rows()
        self.assertTrue(r[HOOK][0])
        self.assertTrue(r[PATH][0])
        self.assertTrue(r[DUP][0])

    def test_collect_reads_ws_src_settings(self):
        self.project(settings_json(GOOD))
        cfg = {"roles": {"coding": "codex"}, "workspace": {"ws_dir": os.path.dirname(self.src)}}
        saved = preflight.DEFAULT_SETTINGS
        preflight.DEFAULT_SETTINGS = ()
        self.addCleanup(setattr, preflight, "DEFAULT_SETTINGS", saved)
        rows = {r[1]: r for r in preflight.collect(cfg, run=lambda c, **k: (1, "", ""), which=lambda c: None)}
        self.assertTrue(rows[HOOK][0], rows[HOOK])
        self.assertTrue(rows[PATH][0], rows[PATH])

    def test_collect_ignores_global_when_ws_src_lacks_hook(self):
        self.global_(GOOD)
        cfg = {"roles": {"coding": "codex"}, "workspace": {"ws_dir": os.path.dirname(self.src)}}
        saved = preflight.DEFAULT_SETTINGS
        preflight.DEFAULT_SETTINGS = (self.glob,)
        self.addCleanup(setattr, preflight, "DEFAULT_SETTINGS", saved)
        rows = {r[1]: r for r in preflight.collect(cfg, run=lambda c, **k: (1, "", ""), which=lambda c: None)}
        self.assertFalse(rows[HOOK][0])
        self.assertFalse(rows[PATH][0])


if __name__ == "__main__":
    unittest.main()
