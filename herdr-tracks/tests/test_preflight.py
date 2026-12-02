import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402

CFG = {
    "roles": {"coding": "codex", "review": "claude", "research": "agy"},
    "forge": {"type": "github", "host": "github.com", "repo": "o/r",
              "accounts": {"admin": "a1", "builder": "a2"}},
}
MACHINE = {"label": "Win", "ssh_target": "u@h", "ssh_key": "/k"}


def fake_run(fail=(), machines=None):
    """fail: 命令字串含有其中任一片段就回傳失敗。"""
    def run(cmd, timeout=15):
        line = " ".join(cmd)
        if any(f in line for f in fail):
            return 1, "", "boom"
        if cmd[:3] == ["herdr", "machine", "list"]:
            return 0, json.dumps(machines if machines is not None else []), ""
        return 0, "ok", ""
    return run


def names(rows, ok):
    return [r[1] for r in rows if r[0] is ok]


class PreflightTest(unittest.TestCase):
    def test_all_pass_local(self):
        rows = preflight.collect(CFG, run=fake_run(), which=lambda c: "/bin/" + c)
        self.assertEqual(names(rows, False), [])
        self.assertIn("gh 帳號 admin=a1", names(rows, True))

    def test_missing_herdr_reports_fix(self):
        rows = preflight.collect(CFG, run=fake_run(), which=lambda c: None if c == "herdr" else "/bin/" + c)
        bad = [r for r in rows if not r[0] and r[1] == "herdr 已安裝"]
        self.assertEqual(len(bad), 1)
        self.assertTrue(bad[0][3])  # 有補法

    def test_only_needed_agent_clis_checked(self):
        rows = preflight.collect({"roles": {"coding": "codex"}}, run=fake_run(), which=lambda c: "/bin/" + c)
        agents = {r[1] for r in rows if r[1].startswith("agent CLI")}
        self.assertEqual(agents, {"agent CLI：claude", "agent CLI：codex"})

    def test_missing_gh_account_fails_only_that_account(self):
        rows = preflight.collect(CFG, run=fake_run(fail=["--user a2"]), which=lambda c: "/bin/" + c)
        self.assertEqual(names(rows, False), ["gh 帳號 builder=a2"])

    def test_gitlab_not_implemented(self):
        cfg = {"forge": {"type": "gitlab"}}
        rows = preflight.collect(cfg, run=fake_run(), which=lambda c: "/bin/" + c)
        self.assertIn("forge：gitlab", names(rows, False))

    def test_remote_machine_not_saved(self):
        cfg = dict(CFG, machine=MACHINE)
        rows = preflight.collect(cfg, run=fake_run(machines=[]), which=lambda c: "/bin/" + c)
        self.assertIn("herdr machine：Win", names(rows, False))

    def test_remote_all_pass(self):
        cfg = dict(CFG, machine=MACHINE)
        saved = [{"label": "Win", "enabled": True}]
        orig = os.path.exists
        os.path.exists = lambda p: True if p == "/k" else orig(p)
        try:
            rows = preflight.collect(cfg, run=fake_run(machines=saved), which=lambda c: "/bin/" + c)
        finally:
            os.path.exists = orig
        self.assertEqual(names(rows, False), [])
        self.assertIn("SSH 免密碼登入", names(rows, True))

    def test_ssh_login_failure_has_fix(self):
        cfg = dict(CFG, machine=MACHINE)
        saved = [{"label": "Win", "enabled": True}]
        rows = preflight.collect(cfg, run=fake_run(machines=saved, fail=["echo ok"]), which=lambda c: "/bin/" + c)
        bad = [r for r in rows if r[1] == "SSH 免密碼登入"]
        self.assertFalse(bad[0][0])
        self.assertIn("authorized_keys", bad[0][3])

    def _remote(self, fail=()):
        cfg = dict(CFG, machine=MACHINE)
        saved = [{"label": "Win", "enabled": True}]
        orig = os.path.exists
        os.path.exists = lambda p: True if p == "/k" else orig(p)
        try:
            return preflight.collect(cfg, run=fake_run(machines=saved, fail=fail), which=lambda c: "/bin/" + c)
        finally:
            os.path.exists = orig

    def test_remote_gh_accounts_logged_in(self):
        rows = self._remote()
        self.assertIn("遠端 gh 帳號 admin=a1", names(rows, True))
        self.assertIn("遠端 gh 帳號 builder=a2", names(rows, True))

    def test_remote_gh_account_missing_has_fix(self):
        rows = self._remote(fail=["u@h gh auth token --user a2"])
        bad = [r for r in rows if not r[0]]
        self.assertEqual([r[1] for r in bad], ["遠端 gh 帳號 builder=a2"])
        self.assertIn("gh auth login", bad[0][3])

    def test_remote_gh_check_does_not_leak_token(self):
        for r in self._remote():
            if r[1].startswith("遠端 gh 帳號"):
                self.assertEqual(r[2], "")

    def test_preflight_never_mutates(self):
        seen = []

        def run(cmd, timeout=15):
            seen.append(cmd)
            return 0, "[]", ""
        preflight.collect(dict(CFG, machine=MACHINE), run=run, which=lambda c: "/bin/" + c)
        forbidden = {"add", "remove", "enable", "disable", "reconnect", "login", "switch", "start", "run", "prompt"}
        for cmd in seen:
            self.assertFalse(forbidden & set(cmd[1:3]), cmd)


if __name__ == "__main__":
    unittest.main()
