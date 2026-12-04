"""init 不寫進 git 工作樹（#250）：skill 的設定、政策檔、hook 腳本、狀態一律放 <ws>，不進 repo 歷史。
強制點：ensure_outside_git（run 入口與 Context.write_text 都呼叫）；在 git repo 內一律拒絕，附原因與修正範例。"""
import os
import subprocess
import unittest

from init_helpers import FakeItem, WsCase, init, snapshot


def git_init(d):
    os.makedirs(d, exist_ok=True)
    subprocess.run(["git", "init", "-q", d], check=True, capture_output=True)


class EnsureOutsideGitTest(WsCase):
    def test_plain_directory_and_not_yet_existing_child_are_fine(self):
        init.ensure_outside_git(self.ws)
        init.ensure_outside_git(os.path.join(self.ws, ".herdr-tracks", "init.json"))

    def test_nested_repo_inside_ws_does_not_taint_ws(self):
        git_init(os.path.join(self.ws, "src"))
        init.ensure_outside_git(self.ws)
        init.ensure_outside_git(os.path.join(self.ws, ".herdr-tracks", "init.json"))

    def test_inside_work_tree_is_refused_with_reason_and_fix(self):
        repo = os.path.join(self.tmp, "repo")
        git_init(repo)
        for p in (repo, os.path.join(repo, "sub"), os.path.join(repo, "a", "b", "new.txt")):
            with self.assertRaises(init.UnsafeLocation, msg=p) as cm:
                init.ensure_outside_git(p)
            self.assertIn("git", str(cm.exception))
            self.assertIn("--ws", str(cm.exception))      # 修正範例

    def test_inside_dot_git_dir_is_refused(self):
        repo = os.path.join(self.tmp, "repo")
        git_init(repo)
        with self.assertRaises(init.UnsafeLocation):
            init.ensure_outside_git(os.path.join(repo, ".git", "hooks", "x"))

    def test_symlink_into_a_repo_is_refused(self):
        repo = os.path.join(self.tmp, "repo")
        git_init(repo)
        link = os.path.join(self.tmp, "link_ws")
        os.symlink(repo, link)
        with self.assertRaises(init.UnsafeLocation):
            init.ensure_outside_git(os.path.join(link, ".herdr-tracks"))

    def test_git_env_vars_cannot_fool_the_check(self):
        repo = os.path.join(self.tmp, "repo")
        git_init(repo)
        old = os.environ.get("GIT_DIR")
        os.environ["GIT_DIR"] = os.path.join(self.tmp, "elsewhere")
        self.addCleanup(lambda: os.environ.pop("GIT_DIR", None) if old is None else os.environ.__setitem__("GIT_DIR", old))
        with self.assertRaises(init.UnsafeLocation):
            init.ensure_outside_git(os.path.join(repo, "x"))


class RunGuardTest(WsCase):
    def test_ws_inside_a_repo_is_refused_in_dry_run_and_apply_and_writes_nothing(self):
        repo = os.path.join(self.tmp, "repo")
        git_init(repo)
        ws = os.path.join(repo, "demo_ws")
        os.makedirs(ws)
        fake = FakeItem("a")
        reg = []
        init.register(fake.item(), registry=reg)
        before = snapshot(self.tmp)
        for kw in (dict(), dict(dry_run=False, consent=True)):
            with self.assertRaises(init.UnsafeLocation):
                init.run(ws, registry=reg, home=self.home, **kw)
            self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(fake.applied, 0)

    def test_writer_refuses_path_in_a_nested_repo_even_with_consent(self):
        git_init(os.path.join(self.ws, "src"))
        ctx = init.Context(self.ws, self.home, True)
        before = snapshot(self.tmp)
        with self.assertRaises(init.UnsafeLocation):
            ctx.write_text(os.path.join(self.ws, "src", "policy.toml"), "x")
        self.assertEqual(snapshot(self.tmp), before)

    def test_writer_refuses_path_outside_ws(self):
        ctx = init.Context(self.ws, self.home, True)
        before = snapshot(self.tmp)
        for p in (os.path.join(self.tmp, "other.txt"), os.path.join(self.ws, "..", "other.txt")):
            with self.assertRaises(init.InitError, msg=p):
                ctx.write_text(p, "x")
        self.assertEqual(snapshot(self.tmp), before)

    def test_writer_still_writes_plain_ws_files(self):
        p = os.path.join(self.ws, ".herdr-tracks", "ok.txt")
        init.Context(self.ws, self.home, True).write_text(p, "x")
        self.assertTrue(os.path.isfile(p))


if __name__ == "__main__":
    unittest.main()


class GitFailureModesTest(WsCase):
    """git 判定失敗時一律拒絕（fail closed）：只有明確的「不是 git repo」才放行。"""

    def fake_git(self, rc, stderr, stdout=""):
        calls = []

        def fake(cmd, **kw):
            calls.append((cmd, kw))
            return subprocess.CompletedProcess(cmd, rc, stdout, stderr)
        old = init.subprocess.run
        init.subprocess.run = fake
        self.addCleanup(setattr, init.subprocess, "run", old)
        init.subprocess.run = fake
        return calls

    def test_dubious_ownership_is_refused_not_treated_as_outside_git(self):
        self.fake_git(128, "fatal: detected dubious ownership in repository at '/x'\n")
        with self.assertRaises(init.UnsafeLocation):
            init.ensure_outside_git(os.path.join(self.ws, "state.json"))

    def test_other_git_errors_are_refused(self):
        self.fake_git(1, "fatal: something unexpected\n")
        with self.assertRaises(init.UnsafeLocation):
            init.ensure_outside_git(os.path.join(self.ws, "state.json"))

    def test_plain_not_a_repo_is_allowed(self):
        self.fake_git(128, "fatal: not a git repository (or any parent up to mount point /)\n")
        init.ensure_outside_git(os.path.join(self.ws, "state.json"))

    def test_git_is_run_with_c_locale_and_safe_directory_override(self):
        calls = self.fake_git(128, "fatal: not a git repository\n")
        init.ensure_outside_git(os.path.join(self.ws, "state.json"))
        cmd, kw = calls[0]
        self.assertEqual(kw["env"].get("LC_ALL"), "C")
        self.assertIn("safe.directory=*", cmd)
