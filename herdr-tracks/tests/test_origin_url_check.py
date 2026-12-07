import os
import subprocess
import tempfile
import unittest

import _paths  # noqa: F401
import preflight  # noqa: E402
import push_branch  # noqa: E402

AT = "@"
CFG = {"forge": {"type": "github", "host": "github.com", "repo": "owner/repo"}}


class CheckUrlCaseTest(unittest.TestCase):
    def test_case_only_differences_are_accepted(self):
        for url in ("https://github.com/Owner/Repo", "https://github.com/OWNER/repo.git", "https://GitHub.com/owner/Repo.git"):
            with self.subTest(url=url):
                push_branch.check_url(url, CFG)

    def test_ssh_userinfo_and_other_repos_still_refused(self):
        for url in (f"git{AT}github.com:owner/repo.git", f"ssh://git{AT}github.com/owner/repo.git",
                    f"https://user{AT}github.com/Owner/Repo.git", "https://github.com/Owner/Other",
                    "http://github.com/owner/repo", "https://github.com/owner/repo.git/../x",
                    "https://github.com/owner/repo.GIT/x"):
            with self.subTest(url=url):
                with self.assertRaises(push_branch.Refused):
                    push_branch.check_url(url, CFG)


def fake_run(cmd, timeout=15, env=None):
    if cmd[:3] == ["gh", "auth", "token"]:
        return 0, "tok", ""
    return 1, "", "offline"


class PreflightOriginTest(unittest.TestCase):
    NAME = "src 的 origin 可供 push_branch 推送"

    def rows(self, origin):
        with tempfile.TemporaryDirectory() as d:
            ws = os.path.join(d, "p_ws")
            src = os.path.join(ws, "src")
            os.makedirs(src)
            subprocess.run(["git", "init", "-q", src], check=True)
            subprocess.run(["git", "-C", src, "remote", "add", "origin", origin], check=True)
            cfg = {**CFG, "workspace": {"ws_dir": ws, "default_branch": "agent"}}
            scan = os.path.join(d, "scan")
            os.makedirs(scan)
            rows = preflight.collect(cfg, run=fake_run, which=lambda c: None, scan_root=scan, sleep=lambda s: None)
        return {r[1]: r for r in rows}

    def test_ssh_origin_fails_early_with_fix(self):
        row = self.rows(f"git{AT}github.com:owner/repo.git").get(self.NAME)
        self.assertIsNotNone(row)
        ok, _, _, fix = row
        self.assertFalse(ok)
        self.assertIn("remote set-url origin https://github.com/owner/repo.git", fix)

    def test_https_origin_passes(self):
        row = self.rows("https://github.com/Owner/Repo.git").get(self.NAME)
        self.assertIsNotNone(row)
        self.assertTrue(row[0], row)


if __name__ == "__main__":
    unittest.main()
