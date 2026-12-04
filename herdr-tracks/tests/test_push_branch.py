"""builder 推送自己的 feature 分支（#295）：固定參數的 push_branch.py。
只收 --config 與 --worktree；分支取自 worktree 的 HEAD，只推 (feat|fix|docs|chore|test|refactor)/<n>-<slug>，
不推 agent／main／預設分支，不 force、不刪除、不 mirror／all／tags；帳號取自設定檔的 builder，
token 只在子行程環境變數，不出現在參數、輸出或錯誤訊息；不改全域設定、不切換 active 帳號。"""
import contextlib
import io
import json
import os
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import push_branch  # noqa: E402

TOKEN = "ghs_FAKEtoken0123456789abcdef"
AT = "@"   # URL 內的帳號分隔字（拆開寫，避免被隱私掃描當成信箱）
WT = "/w/demo_ws/worktree/295/policy-gaps"
CFG = """
[forge]
type = "github"
host = "github.com"
repo = "o/r"

[forge.accounts]
admin   = "owner-a"
lead    = "lead-a"
builder = "builder-a"
"""


class FakeRun:
    def __init__(self, branch="feat/295-policy-gaps", url="https://github.com/o/r.git", push_rc=0, push_err="",
                 origin_head="origin/agent"):
        self.calls = []
        self.branch, self.url, self.push_rc, self.push_err, self.origin_head = branch, url, push_rc, push_err, origin_head

    def __call__(self, argv, cwd=None, env=None):
        self.calls.append({"argv": list(argv), "cwd": cwd, "env": dict(env) if env is not None else None})
        a = list(argv)
        if a[:2] == ["gh", "auth"]:
            return 0, TOKEN + "\n", ""
        if "symbolic-ref" in a and "HEAD" in a:
            return (0, self.branch + "\n", "") if self.branch else (1, "", "fatal: ref HEAD is not a symbolic ref")
        if "symbolic-ref" in a:
            return (0, self.origin_head + "\n", "") if self.origin_head else (1, "", "")
        if "get-url" in a:
            return 0, self.url + "\n", ""
        if "push" in a:
            return self.push_rc, "", self.push_err
        return 1, "", f"unexpected {a}"

    def pushes(self):
        return [c for c in self.calls if "push" in c["argv"]]

    def token_fetches(self):
        return [c for c in self.calls if c["argv"][:2] == ["gh", "auth"]]


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        self.cfg = os.path.join(d, "config.toml")
        self.write_cfg(CFG)

    def write_cfg(self, text):
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(text)

    def run_main(self, run, argv=None, environ=None):
        out, err = io.StringIO(), io.StringIO()
        argv = argv if argv is not None else ["--config", self.cfg, "--worktree", WT]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = push_branch.main(argv, run=run, environ=environ if environ is not None else {"PATH": "/usr/bin"})
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()


class HappyPathTest(Base):
    def test_pushes_current_branch_with_builder_account_and_explicit_refspec(self):
        run = FakeRun()
        rc, out, err = self.run_main(run)
        self.assertEqual(rc, 0, err)
        self.assertEqual(run.token_fetches()[0]["argv"], ["gh", "auth", "token", "--user", "builder-a"])
        [p] = run.pushes()
        argv = p["argv"]
        self.assertEqual(argv[:3], ["git", "-C", WT])
        self.assertEqual(argv[-3:], ["push", "origin", "refs/heads/feat/295-policy-gaps:refs/heads/feat/295-policy-gaps"])
        self.assertIn("credential.helper=", argv)
        for bad in ("--force", "-f", "--force-with-lease", "--delete", "-d", "--mirror", "--all", "--tags", "--prune"):
            self.assertNotIn(bad, argv)
        self.assertFalse(any(x.startswith("+") or x.startswith(":") for x in argv))
        res = json.loads(out.splitlines()[0])
        self.assertEqual(res["status"], "pushed")
        self.assertEqual(res["branch"], "feat/295-policy-gaps")
        self.assertEqual(res["account"], "builder-a")

    def test_token_only_in_child_env_never_in_argv_or_output(self):
        run = FakeRun()
        rc, out, err = self.run_main(run)
        self.assertEqual(rc, 0)
        for c in run.calls:
            self.assertFalse(any(TOKEN in x for x in c["argv"]), c["argv"])
        [p] = run.pushes()
        self.assertIn(TOKEN, p["env"].values())
        self.assertNotIn(TOKEN, out + err)

    def test_child_env_is_sanitized_and_never_prompts(self):
        run = FakeRun()
        environ = {"PATH": "/usr/bin", "GIT_TRACE": "1", "GIT_TRACE_CURL": "1", "GIT_CURL_VERBOSE": "1",
                   "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "x",
                   "GIT_CONFIG_PARAMETERS": "'credential.helper'='x'", "GIT_ASKPASS": "/x", "SSH_ASKPASS": "/x",
                   "GH_TOKEN": "other", "GITHUB_TOKEN": "other"}
        rc, _, _ = self.run_main(run, environ=environ)
        self.assertEqual(rc, 0)
        env = run.pushes()[0]["env"]
        for k in ("GIT_TRACE", "GIT_TRACE_CURL", "GIT_CURL_VERBOSE", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0",
                  "GIT_CONFIG_VALUE_0", "GIT_CONFIG_PARAMETERS", "GIT_ASKPASS", "SSH_ASKPASS", "GITHUB_TOKEN"):
            self.assertNotIn(k, env)
        self.assertEqual(env.get("GIT_TERMINAL_PROMPT"), "0")
        tok_env = run.token_fetches()[0]["env"]
        self.assertNotIn("GH_TOKEN", tok_env)       # 取 token 時不讓外層 GH_TOKEN 蓋過 --user
        self.assertNotIn("GITHUB_TOKEN", tok_env)

    def test_push_failure_output_is_redacted(self):
        run = FakeRun(push_rc=1, push_err=f"remote: rejected https://x-access-token:{TOKEN}{AT}github.com/o/r\n")
        rc, out, err = self.run_main(run)
        self.assertEqual(rc, 1)
        self.assertNotIn(TOKEN, out + err)


class RefuseTest(Base):
    def assert_refused(self, run, rc, out, err, fetched=False):
        self.assertEqual(rc, 2, out + err)
        self.assertEqual(run.pushes(), [])
        if not fetched:
            self.assertEqual(run.token_fetches(), [])   # 拒絕時不取 token
        self.assertNotIn(TOKEN, out + err)

    def test_refuses_protected_and_malformed_branches(self):
        for b in ("agent", "main", "master", "feat/main", "feature/295-x", "feat/x", "feat/295-", "feat/295",
                  "feat/295-x/y", "feat/295-x..y", "feat/295-X", "hotfix/295-x", "feat/295-x.lock", "feat/abc-x"):
            with self.subTest(branch=b):
                run = FakeRun(branch=b)
                self.assert_refused(run, *self.run_main(run))

    def test_allows_each_branch_type(self):
        for t in ("feat", "fix", "docs", "chore", "test", "refactor"):
            with self.subTest(type=t):
                run = FakeRun(branch=f"{t}/295-a-b.c_d")
                rc, out, err = self.run_main(run)
                self.assertEqual(rc, 0, err)

    def test_refuses_detached_head(self):
        run = FakeRun(branch=None)
        self.assert_refused(run, *self.run_main(run))

    def test_refuses_default_branch_from_config_and_origin_head(self):
        self.write_cfg(CFG.replace("[forge]", '[workspace]\ndefault_branch = "feat/1-trunk"\n\n[forge]'))
        run = FakeRun(branch="feat/1-trunk")
        self.assert_refused(run, *self.run_main(run))
        self.write_cfg(CFG)
        run = FakeRun(branch="feat/2-trunk", origin_head="origin/feat/2-trunk")
        self.assert_refused(run, *self.run_main(run))

    def test_refuses_origin_not_matching_config(self):
        for url in (f"git{AT}github.com:o/r.git", "https://github.com/evil/r.git", "https://example.invalid/o/r.git",
                    f"https://x-access-token:{TOKEN}{AT}github.com/o/r.git", f"https://user{AT}github.com/o/r.git",
                    "http://github.com/o/r.git", "/w/demo_ws/src", "https://github.com/o/r.git/../x"):
            with self.subTest(url=url):
                run = FakeRun(url=url)
                self.assert_refused(run, *self.run_main(run))

    def test_accepts_origin_with_or_without_dot_git(self):
        for url in ("https://github.com/o/r", "https://github.com/o/r.git"):
            with self.subTest(url=url):
                run = FakeRun(url=url)
                self.assertEqual(self.run_main(run)[0], 0)

    def test_refuses_without_builder_account(self):
        self.write_cfg(CFG.replace('builder = "builder-a"\n', ""))
        run = FakeRun()
        self.assert_refused(run, *self.run_main(run))


class FixedArgsTest(Base):
    def test_extra_or_abbreviated_arguments_rejected_before_any_command(self):
        for extra in (["--force"], ["-f"], ["--branch", "agent"], ["--all"], ["--tags"], ["--mirror"], ["--delete"],
                      ["+feat/295-x"], [":feat/295-x"], ["origin", "main"], ["--account", "owner-a"], ["--remote", "x"]):
            with self.subTest(extra=extra):
                run = FakeRun()
                rc, out, err = self.run_main(run, ["--config", self.cfg, "--worktree", WT, *extra])
                self.assertEqual(rc, 2)
                self.assertEqual(run.calls, [])
        run = FakeRun()
        rc, _, _ = self.run_main(run, ["--conf", self.cfg, "--wor", WT])   # 不接受縮寫
        self.assertEqual(rc, 2)
        self.assertEqual(run.calls, [])

    def test_missing_arguments_rejected(self):
        for argv in ([], ["--config", "x"], ["--worktree", WT]):
            with self.subTest(argv=argv):
                run = FakeRun()
                self.assertEqual(self.run_main(run, argv)[0], 2)
                self.assertEqual(run.calls, [])


if __name__ == "__main__":
    unittest.main()
