import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402
from fake_pane import FakePanes  # noqa: E402

STATUS = """github.com
  ✓ Logged in to github.com account alice (<home>/.config/gh/hosts.yml)
  - Active account: false
  - Git operations protocol: https

  ✓ Logged in to github.com account bob (<home>/.config/gh/hosts.yml)
  - Active account: true
  - Git operations protocol: https
"""
CFG = {"forge": {"type": "github", "host": "github.com", "accounts": {"admin": "bob", "builder": "alice"}}}
MACHINE = {"label": "Win", "ssh_target": "<user>@<host>", "ssh_key": "/k"}


def make_run(status=STATUS, rc=0, remote_status=None, calls=None):
    panes = FakePanes(lambda a, acct: (0, "{}", ""), status=remote_status if remote_status is not None else status)

    def run(cmd, timeout=15, env=None):
        if calls is not None:
            calls.append((cmd, env))
        line = " ".join(cmd)
        if cmd[:3] == ["gh", "auth", "status"]:
            return rc, status, ""
        if cmd[:2] == ["herdr", "--machine"] and cmd[3:4] == ["pane"]:
            return panes.handle(cmd)
        return 0, "", ""
    return run


def row(cfg, name="gh active 帳號", **kw):
    with tempfile.TemporaryDirectory() as d:
        rows = preflight.collect(cfg, run=make_run(**kw), which=lambda c: "/bin/" + c, scan_root=d,
                                 sleep=lambda s: None)
    found = [r for r in rows if r[1] == name]
    return found[0] if found else None


class ParseTest(unittest.TestCase):
    def test_parse_active(self):
        self.assertEqual(preflight.parse_active(STATUS), "bob")

    def test_parse_none_when_no_active(self):
        self.assertIsNone(preflight.parse_active(STATUS.replace("true", "false")))

    def test_parse_none_on_garbage(self):
        self.assertIsNone(preflight.parse_active("not logged in"))


class ActiveRowTest(unittest.TestCase):
    def test_active_in_roles_is_info_and_says_not_depended_on(self):
        r = row(CFG)
        self.assertTrue(r[0])
        self.assertIn("bob", r[2])
        self.assertIn("admin", r[2])
        self.assertIn("不依賴", r[2])

    def test_active_not_in_roles_says_unrelated(self):
        r = row({"forge": {"type": "github", "accounts": {"builder": "alice"}}})
        self.assertTrue(r[0])
        self.assertIn("與本工具無關", r[2])

    def test_unknown_active_still_passes(self):
        r = row(CFG, status="", rc=1)
        self.assertTrue(r[0])
        self.assertIn("無法判定", r[2])

    def test_never_changes_exit_status(self):
        for kw in ({}, {"status": "", "rc": 1}):
            self.assertTrue(row(CFG, **kw)[0])

    def test_mentions_logout_risk(self):
        self.assertIn("logout", row(CFG)[2])

    def test_uses_read_only_auth_status(self):
        calls = []
        row(CFG, calls=calls)
        cmds = [c for c, _ in calls if c[:2] == ["gh", "auth"]]
        self.assertIn(["gh", "auth", "status"], cmds)
        for c in cmds:
            self.assertNotIn(c[2], ("switch", "login", "logout", "refresh", "setup-git"))

    def test_remote_active_row_is_independent(self):
        cfg = dict(CFG, machine=MACHINE)
        r = row(cfg, name="遠端 gh active 帳號", remote_status=STATUS.replace("bob", "carol"))
        self.assertTrue(r[0])
        self.assertIn("carol", r[2])
        self.assertIn("各自獨立", r[2])

    def test_no_remote_row_without_machine(self):
        self.assertIsNone(row(CFG, name="遠端 gh active 帳號"))


if __name__ == "__main__":
    unittest.main()
