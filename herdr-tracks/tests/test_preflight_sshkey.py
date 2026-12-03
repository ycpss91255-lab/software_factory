"""預檢的 SSH 私鑰檢查（#199）：登入成功時不判失敗，ssh_key 可省略。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import test_preflight as tp  # noqa: E402  （同時載入隱藏設定檔的 hook 替身）
preflight = tp.preflight

SAVED = [{"label": "Win", "enabled": True}]


def run_case(machine, key_exists, login_ok=True):
    cfg = dict(tp.CFG, machine=machine)
    calls = []
    fail = [] if login_ok else ["echo ok"]
    orig = os.path.exists
    os.path.exists = lambda p: key_exists if p == os.path.expanduser(machine.get("ssh_key", "/nope")) else orig(p)
    try:
        rows = preflight.collect(cfg, run=tp.fake_run(machines=SAVED, fail=fail, calls=calls),
                                 which=lambda c: "/bin/" + c, sleep=lambda s: None)
    finally:
        os.path.exists = orig
    return rows, calls


def row(rows, prefix):
    return [r for r in rows if r[1].startswith(prefix)]


def ssh_calls(calls):
    return [c for c, _ in calls if c and c[0] == "ssh"]


class SshKeyTest(unittest.TestCase):
    def test_key_not_configured_no_key_check_and_no_dash_i(self):
        m = {"label": "Win", "ssh_target": "u@h"}
        rows, calls = run_case(m, False)
        self.assertEqual(row(rows, "SSH 私鑰"), [])
        self.assertTrue(row(rows, "SSH 免密碼登入")[0][0])
        self.assertTrue(ssh_calls(calls))
        self.assertTrue(all("-i" not in c for c in ssh_calls(calls)))

    def test_key_configured_and_exists_is_ok_and_used(self):
        m = {"label": "Win", "ssh_target": "u@h", "ssh_key": "/k"}
        rows, calls = run_case(m, True)
        self.assertTrue(row(rows, "SSH 私鑰存在")[0][0])
        self.assertTrue(all("-i" in c and "/k" in c for c in ssh_calls(calls)))

    def test_key_missing_but_login_ok_is_warning_not_failure(self):
        m = {"label": "Win", "ssh_target": "u@h", "ssh_key": "/k"}
        rows, calls = run_case(m, False, login_ok=True)
        r = row(rows, "SSH 私鑰")[0]
        self.assertTrue(r[0], "登入成功時不該判失敗")
        self.assertIn("警告", r[1])
        self.assertIn("ssh_key", r[3])
        self.assertTrue(row(rows, "SSH 免密碼登入")[0][0])
        self.assertTrue(all("-i" not in c for c in ssh_calls(calls)), "金鑰不存在時不帶 -i")

    def test_key_missing_and_login_fails_is_failure(self):
        m = {"label": "Win", "ssh_target": "u@h", "ssh_key": "/k"}
        rows, _ = run_case(m, False, login_ok=False)
        self.assertFalse(row(rows, "SSH 私鑰")[0][0])
        self.assertFalse(row(rows, "SSH 免密碼登入")[0][0])

    def test_home_path_is_not_printed(self):
        home = os.path.expanduser("~")
        m = {"label": "Win", "ssh_target": "u@h", "ssh_key": "~/.ssh/id_missing"}
        rows, _ = run_case(m, False, login_ok=True)
        for r in rows:
            self.assertNotIn(home, f"{r[1]} {r[2]} {r[3]}")


if __name__ == "__main__":
    unittest.main()
