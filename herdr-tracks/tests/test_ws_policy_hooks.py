import json
import os
import tempfile
import unittest

import _paths  # noqa: F401
import preflight  # noqa: E402

HOOK = "必要 hook：gh_explicit_account.py"
PATH = "必要 hook 路徑：gh_explicit_account.py"
DUP = "必要 hook：gh_explicit_account.py 全域重複註冊（警告）"
REPO_STYLE = 'python3 -I "$CLAUDE_PROJECT_DIR"/herdr-tracks/hooks/gh_explicit_account.py'


def settings_json(command, event="PreToolUse", matcher="Bash"):
    return {"hooks": {event: [{"matcher": matcher, "hooks": [{"type": "command", "command": command}]}]}}


class WsPolicyHooksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.ws = os.path.join(self.tmp, "demo_ws")
        self.src = os.path.join(self.ws, "src")
        self.hook = os.path.join(self.ws, ".herdr-tracks", "app", "hooks", "gh_explicit_account.py")
        os.makedirs(os.path.dirname(self.hook))
        os.makedirs(os.path.join(self.src, "herdr-tracks", "hooks"))
        for p in (self.hook, os.path.join(self.src, "herdr-tracks", "hooks", "gh_explicit_account.py")):
            open(p, "w").close()
        self.good = f"python3 -I {self.hook}"
        self.glob = os.path.join(self.tmp, "global.json")

    def write(self, base, data):
        os.makedirs(os.path.join(base, ".claude"), exist_ok=True)
        with open(os.path.join(base, ".claude", "settings.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def global_(self, command):
        with open(self.glob, "w", encoding="utf-8") as f:
            json.dump(settings_json(command), f)

    def rows(self):
        out = []
        preflight.check_policy(lambda *r: out.append(r), {}, ws=self.ws, global_files=[self.glob])
        return {r[1]: r for r in out}

    def test_ws_hook_with_existing_absolute_path_passes(self):
        self.write(self.ws, settings_json(self.good))
        r = self.rows()
        self.assertTrue(r[HOOK][0], r[HOOK])
        self.assertTrue(r[PATH][0], r[PATH])
        self.assertIn(self.hook, r[PATH][2])
        self.assertNotIn(DUP, r)

    def test_src_project_dir_hook_is_not_required_and_does_not_count(self):
        self.write(self.ws, settings_json(self.good))
        r = self.rows()
        self.assertTrue(r[PATH][0], r[PATH])
        os.remove(os.path.join(self.ws, ".claude", "settings.json"))
        self.write(self.src, settings_json(REPO_STYLE))
        r = self.rows()
        self.assertFalse(r[HOOK][0])
        self.assertFalse(r[PATH][0])

    def test_ws_missing_hook_fails_with_init_fix(self):
        self.write(self.ws, settings_json("echo other"))
        r = self.rows()
        self.assertFalse(r[HOOK][0])
        self.assertFalse(r[PATH][0])
        self.assertIn("ws-harness", r[PATH][3])

    def test_ws_hook_using_project_dir_fails(self):
        self.write(self.ws, settings_json(REPO_STYLE))
        r = self.rows()
        self.assertFalse(r[PATH][0])
        self.assertIn("CLAUDE_PROJECT_DIR", r[PATH][2])

    def test_ws_hook_with_relative_path_fails(self):
        self.write(self.ws, settings_json("python3 -I .herdr-tracks/app/hooks/gh_explicit_account.py"))
        self.assertFalse(self.rows()[PATH][0])

    def test_ws_hook_file_missing_fails(self):
        os.remove(self.hook)
        self.write(self.ws, settings_json(self.good))
        r = self.rows()
        self.assertFalse(r[PATH][0])
        self.assertIn(self.hook, r[PATH][2])

    def test_ws_hook_under_other_event_or_matcher_fails(self):
        for data in (settings_json(self.good, event="PostToolUse"), settings_json(self.good, matcher="Edit")):
            self.write(self.ws, data)
            self.assertFalse(self.rows()[PATH][0], data)

    def test_broken_ws_json_fails(self):
        os.makedirs(os.path.join(self.ws, ".claude"))
        with open(os.path.join(self.ws, ".claude", "settings.json"), "w") as f:
            f.write("{not json")
        self.assertFalse(self.rows()[PATH][0])

    def test_global_only_fails(self):
        self.global_(self.good)
        r = self.rows()
        self.assertFalse(r[HOOK][0])
        self.assertFalse(r[PATH][0])

    def test_global_and_ws_both_registered_warns(self):
        self.write(self.ws, settings_json(self.good))
        self.global_("python3 -I /x/herdr-tracks/hooks/gh_explicit_account.py")
        r = self.rows()
        self.assertTrue(r[PATH][0])
        self.assertTrue(r[DUP][0])

    def no_ws_rows(self, global_command):
        self.global_(global_command)
        saved = preflight.DEFAULT_SETTINGS
        preflight.DEFAULT_SETTINGS = (self.glob,)
        self.addCleanup(setattr, preflight, "DEFAULT_SETTINGS", saved)
        out = []
        preflight.check_policy(lambda *r: out.append(r), {})
        return {r[1]: r for r in out}

    def test_without_ws_the_repo_settings_do_not_count(self):
        r = self.no_ws_rows("echo other")
        self.assertFalse(r[HOOK][0], r[HOOK])
        self.assertNotIn(PATH, r)

    def test_without_ws_a_global_hook_does_not_pass(self):
        r = self.no_ws_rows(self.good)
        self.assertFalse(r[HOOK][0], r[HOOK])
        self.assertIn("workspace.ws_dir", r[HOOK][2])
        self.assertIn("init", r[HOOK][3])
        self.assertNotIn(PATH, r)

    def test_missing_ws_dir_fails_and_asks_for_init_even_with_global_hook(self):
        self.global_(self.good)
        missing = os.path.join(self.tmp, "nope_ws")
        out = []
        preflight.check_policy(lambda *r: out.append(r), {}, ws=missing, global_files=[self.glob])
        r = {x[1]: x for x in out}
        self.assertFalse(r[HOOK][0], r[HOOK])
        self.assertIn(missing, r[HOOK][2])
        self.assertIn("init", r[HOOK][3])
        self.assertNotIn(PATH, r)

    def collect_rows(self, ws_dir):
        self.global_(self.good)
        saved = preflight.DEFAULT_SETTINGS
        preflight.DEFAULT_SETTINGS = (self.glob,)
        self.addCleanup(setattr, preflight, "DEFAULT_SETTINGS", saved)
        cfg = {"roles": {"coding": "codex"}, "workspace": {"ws_dir": ws_dir}}
        return {r[1]: r for r in preflight.collect(cfg, run=lambda c, **k: (1, "", ""), which=lambda c: None)}

    def test_collect_with_empty_ws_dir_fails_even_with_global_hook(self):
        r = self.collect_rows("")
        self.assertFalse(r[HOOK][0], r[HOOK])
        self.assertIn("workspace.ws_dir", r[HOOK][2])

    def test_collect_with_nonexistent_ws_dir_fails_even_with_global_hook(self):
        missing = os.path.join(self.tmp, "nope_ws")
        r = self.collect_rows(missing)
        self.assertFalse(r[HOOK][0], r[HOOK])
        self.assertIn(missing, r[HOOK][2])

    def test_collect_reads_the_ws_settings_not_src(self):
        self.write(self.ws, settings_json(self.good))
        self.write(self.src, settings_json("echo other"))
        cfg = {"roles": {"coding": "codex"}, "workspace": {"ws_dir": self.ws}}
        saved = preflight.DEFAULT_SETTINGS
        preflight.DEFAULT_SETTINGS = ()
        self.addCleanup(setattr, preflight, "DEFAULT_SETTINGS", saved)
        rows = {r[1]: r for r in preflight.collect(cfg, run=lambda c, **k: (1, "", ""), which=lambda c: None)}
        self.assertTrue(rows[HOOK][0], rows[HOOK])
        self.assertTrue(rows[PATH][0], rows[PATH])


if __name__ == "__main__":
    unittest.main()
