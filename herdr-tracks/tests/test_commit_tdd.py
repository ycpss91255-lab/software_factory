import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import _paths  # noqa: F401
import commit_tdd  # noqa: E402

AT = "@"
NAME = "builder-a"
EMAIL = "42+builder-a@users.noreply.github.com"
IDENT = {"PATH": "/usr/bin", "GIT_AUTHOR_NAME": NAME, "GIT_AUTHOR_EMAIL": EMAIL,
         "GIT_COMMITTER_NAME": NAME, "GIT_COMMITTER_EMAIL": EMAIL}
RED = """test(policy): red — builder 的 commit 只經 commit_tdd.py（#303）

指令：
  python3 -I -m unittest discover -s herdr-tracks/tests -p test_commit_tdd.py

失敗輸出摘要：
  ERROR: test_commit_tdd (unittest.loader._FailedTest)
  ModuleNotFoundError: No module named 'commit_tdd'

為何因預期原因失敗：
  腳本尚未建立

對應 seam：use/commit_tdd.py
"""
GREEN = """feat(policy): 新增 commit_tdd.py（#303）

指令：
  python3 -I -m unittest discover -s herdr-tracks/tests -p test_commit_tdd.py

通過輸出：
  Ran 20 tests … OK

Red: 1234abc
"""


class FakeRun:
    def __init__(self, ws, branch="feat/303-commit-script", staged=True, commit_rc=0, common=None):
        self.calls = []
        self.ws, self.branch, self.staged, self.commit_rc = ws, branch, staged, commit_rc
        self.common = common if common is not None else os.path.join(ws, "src", ".git")

    def __call__(self, argv, cwd=None, env=None, input=None):
        self.calls.append({"argv": list(argv), "env": dict(env) if env is not None else None, "input": input})
        a = list(argv)
        if "--git-common-dir" in a:
            return 0, self.common + "\n", ""
        if "symbolic-ref" in a:
            return (0, self.branch + "\n", "") if self.branch else (1, "", "")
        if "--name-only" in a and "--cached" in a:
            return 0, "herdr-tracks/tests/test_commit_tdd.py" + ("\0" if "-z" in a else "\n"), ""
        if "diff" in a and "--cached" in a:
            return (1 if self.staged else 0), "", ""
        if "commit" in a:
            return self.commit_rc, "[feat/303 abc1234] x\n", ("hook failed" if self.commit_rc else "")
        if a[-2:] == ["rev-parse", "HEAD"]:
            return 0, "abc1234def5678\n", ""
        return 1, "", f"unexpected {a}"

    def commits(self):
        return [c for c in self.calls if "commit" in c["argv"]]


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.ws = os.path.join(d, "demo_ws")
        self.wt = os.path.join(self.ws, "worktree", "303", "commit-script")
        self.box = os.path.join(self.ws, ".box")
        for p in (self.wt, self.box, os.path.join(self.ws, "src", ".git")):
            os.makedirs(p)
        self.msg = self.write(os.path.join(self.box, "i303-msg.txt"), RED)

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def run_main(self, run, argv=None, environ=None):
        out, err = io.StringIO(), io.StringIO()
        argv = argv if argv is not None else ["--worktree", self.wt, "--message-file", self.msg]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = commit_tdd.main(argv, run=run, environ=dict(IDENT if environ is None else environ))
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def refused(self, run, rc, out, needle=None):
        self.assertEqual(rc, 2, out)
        self.assertEqual(run.commits(), [])
        res = json.loads(out.splitlines()[0])
        self.assertEqual(res["status"], "refused")
        if needle:
            self.assertIn(needle, res["reason"])
        return res


class HappyPathTest(Base):
    def test_commits_multiline_red_message_from_stdin_with_fixed_argv(self):
        run = FakeRun(self.ws)
        rc, out, err = self.run_main(run)
        self.assertEqual(rc, 0, out + err)
        [c] = run.commits()
        self.assertEqual(c["argv"], ["git", "-C", self.wt, "commit", "--cleanup=strip", "-F", "-"])
        self.assertEqual(c["input"], RED)
        res = json.loads(out.splitlines()[0])
        self.assertEqual(res["status"], "committed")
        self.assertEqual(res["sha"], "abc1234def5678")
        self.assertEqual(res["branch"], "feat/303-commit-script")

    def test_green_message_passes(self):
        self.write(self.msg, GREEN)
        rc, out, _ = self.run_main(FakeRun(self.ws))
        self.assertEqual(rc, 0, out)

    def test_no_dangerous_flags_ever(self):
        run = FakeRun(self.ws)
        self.run_main(run)
        for c in run.calls:
            for bad in ("--amend", "--no-verify", "-n", "-a", "--all", "--allow-empty", "--no-edit", "-c", "--author",
                        "--date", "--reset-author", "--fixup", "--squash"):
                self.assertNotIn(bad, c["argv"], c["argv"])

    def test_identity_fixed_and_env_sanitized(self):
        run = FakeRun(self.ws)
        environ = dict(IDENT, GIT_DIR="/elsewhere/.git", GIT_WORK_TREE="/elsewhere", GIT_INDEX_FILE="/x/index",
                       GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.email", GIT_CONFIG_VALUE_0="a@b.c",
                       GIT_CONFIG_PARAMETERS="'user.email'='a@b.c'", GIT_AUTHOR_DATE="2001-01-01", GIT_TRACE="1",
                       GIT_COMMITTER_EMAIL="other@users.noreply.github.com")
        rc, out, _ = self.run_main(run, environ=environ)
        self.assertEqual(rc, 0, out)
        env = run.commits()[0]["env"]
        for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0",
                  "GIT_CONFIG_VALUE_0", "GIT_CONFIG_PARAMETERS", "GIT_AUTHOR_DATE", "GIT_TRACE"):
            self.assertNotIn(k, env)
        self.assertEqual((env["GIT_AUTHOR_NAME"], env["GIT_AUTHOR_EMAIL"]), (NAME, EMAIL))
        self.assertEqual((env["GIT_COMMITTER_NAME"], env["GIT_COMMITTER_EMAIL"]), (NAME, EMAIL))


class RefuseTest(Base):
    def test_lint_failure_refused_with_errors(self):
        self.write(self.msg, "test(policy): red — x（#303）\n\n指令：\n  x\n")
        run = FakeRun(self.ws)
        rc, out, _ = self.run_main(run)
        res = self.refused(run, rc, out, "commit_lint")
        self.assertIn("失敗輸出摘要", res["reason"])

    def test_empty_merge_revert_refused(self):
        for text in ("", "\n\n", "# only a comment\n", "Merge branch 'x'（#303）\n", "Revert \"x\"（#303）\n"):
            with self.subTest(text=text):
                self.write(self.msg, text)
                run = FakeRun(self.ws)
                rc, out, _ = self.run_main(run)
                self.refused(run, rc, out)

    def test_privacy_in_message_refused(self):
        self.write(self.msg, GREEN.replace("Ran 20 tests", "Ran 20 tests on 192." + "168.1.20"))
        run = FakeRun(self.ws)
        rc, out, _ = self.run_main(run)
        self.refused(run, rc, out, "commit_lint")

    def test_message_file_outside_box_refused(self):
        outside = self.write(os.path.join(self.wt, "msg.txt"), RED)
        tmp = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
        tmp.write(RED)
        tmp.close()
        self.addCleanup(os.remove, tmp.name)
        link = os.path.join(self.box, "link.txt")
        os.symlink(tmp.name, link)
        for p in (outside, tmp.name, link, os.path.join(self.box, "..", "worktree", "303", "commit-script", "msg.txt")):
            with self.subTest(p=p):
                run = FakeRun(self.ws)
                rc, out, _ = self.run_main(run, argv=["--worktree", self.wt, "--message-file", p])
                self.refused(run, rc, out, ".box")

    def test_missing_or_directory_message_file_refused(self):
        for p in (os.path.join(self.box, "nope.txt"), self.box):
            with self.subTest(p=p):
                run = FakeRun(self.ws)
                rc, out, _ = self.run_main(run, argv=["--worktree", self.wt, "--message-file", p])
                self.refused(run, rc, out)

    def test_worktree_not_under_ws_src_refused(self):
        run = FakeRun(self.ws, common="/elsewhere/repo/.git")
        rc, out, _ = self.run_main(run)
        self.refused(run, rc, out)

    def test_identity_missing_or_not_noreply_refused(self):
        for env in ({"PATH": "/usr/bin"},
                    dict(IDENT, GIT_AUTHOR_EMAIL="someone" + AT + "example.com"),
                    dict(IDENT, GIT_AUTHOR_NAME=""),
                    dict(IDENT, GIT_AUTHOR_EMAIL="x@users.noreply.github.com.evil.example")):
            with self.subTest(env=env):
                run = FakeRun(self.ws)
                rc, out, _ = self.run_main(run, environ=env)
                self.refused(run, rc, out, "noreply")

    def test_protected_or_detached_branch_refused(self):
        for b in ("agent", "main", "master", ""):
            with self.subTest(b=b):
                run = FakeRun(self.ws, branch=b)
                rc, out, _ = self.run_main(run)
                self.refused(run, rc, out)

    def test_nothing_staged_refused_and_never_adds(self):
        run = FakeRun(self.ws, staged=False)
        rc, out, _ = self.run_main(run)
        self.refused(run, rc, out, "git add")
        self.assertFalse(any("add" in c["argv"] for c in run.calls))

    def test_extra_or_abbreviated_args_refused(self):
        base = ["--worktree", self.wt, "--message-file", self.msg]
        for extra in (["--amend"], ["--no-verify"], ["-a"], ["--all"], ["--allow-empty"], ["-m", "x"], ["-F", self.msg],
                      ["--author", "x <x@users.noreply.github.com>"], ["extra"]):
            with self.subTest(extra=extra):
                run = FakeRun(self.ws)
                rc, out, _ = self.run_main(run, argv=base + extra)
                self.refused(run, rc, out)
        run = FakeRun(self.ws)
        rc, out, _ = self.run_main(run, argv=["--work", self.wt, "--message", self.msg])
        self.refused(run, rc, out)

    def test_git_commit_failure_exit_1(self):
        run = FakeRun(self.ws, commit_rc=1)
        rc, out, err = self.run_main(run)
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out.splitlines()[0])["status"], "failed")


@unittest.skipUnless(shutil.which("git"), "需要 git")
class IdentityRecordTest(Base):
    NOENV = {"PATH": "/usr/bin"}

    def setUp(self):
        super().setUp()
        self.cfg = self.write(os.path.join(self.ws, "cfg.toml"), '[forge.accounts]\nbuilder = "builder-a"\n')
        self.rec = os.path.join(self.ws, ".herdr-tracks", "identity", "i303-builder.json")
        self.record()

    def record(self, **over):
        d = {"login": NAME, "name": NAME, "email": EMAIL, "config": self.cfg}
        d.update(over)
        os.makedirs(os.path.dirname(self.rec), exist_ok=True)
        self.write(self.rec, json.dumps(d))

    def test_env_missing_commits_with_recorded_identity(self):
        run = FakeRun(self.ws)
        rc, out, err = self.run_main(run, environ=self.NOENV)
        self.assertEqual(rc, 0, out + err)
        [c] = run.commits()
        for k, v in (("GIT_AUTHOR_NAME", NAME), ("GIT_AUTHOR_EMAIL", EMAIL), ("GIT_COMMITTER_NAME", NAME),
                     ("GIT_COMMITTER_EMAIL", EMAIL)):
            self.assertEqual(c["env"][k], v)

    def test_matching_env_still_commits(self):
        rc, out, err = self.run_main(FakeRun(self.ws), environ=IDENT)
        self.assertEqual(rc, 0, out + err)

    def test_record_not_matching_config_account_refused(self):
        other = "42+other-b@users.noreply.github.com"
        for over in ({"login": "other-b", "name": "other-b", "email": other},
                     {"email": "42+other-b@users.noreply.github.com"},
                     {"name": "other-b"},
                     {"email": "x" + AT + "example.com"}):
            with self.subTest(over=over):
                self.record(**over)
                run = FakeRun(self.ws)
                rc, out, _ = self.run_main(run, environ=self.NOENV)
                self.refused(run, rc, out, "身分記錄")

    def test_config_builder_changed_refused(self):
        self.write(self.cfg, '[forge.accounts]\nbuilder = "other-b"\n')
        run = FakeRun(self.ws)
        rc, out, _ = self.run_main(run, environ=self.NOENV)
        self.refused(run, rc, out, "身分記錄")

    def test_broken_record_or_config_refused(self):
        cases = (lambda: self.write(self.rec, "{not json"),
                 lambda: self.write(self.rec, "[]"),
                 lambda: self.record(config=os.path.join(self.ws, "missing.toml")),
                 lambda: self.record(config=None),
                 lambda: self.write(self.cfg, "not = [toml"))
        for i, broken in enumerate(cases):
            with self.subTest(case=i):
                self.record()
                self.write(self.cfg, '[forge.accounts]\nbuilder = "builder-a"\n')
                broken()
                run = FakeRun(self.ws)
                rc, out, _ = self.run_main(run, environ=self.NOENV)
                self.refused(run, rc, out, "身分記錄")

    def test_env_impersonating_other_account_refused(self):
        other = "7+other-b@users.noreply.github.com"
        for k, v in (("GIT_AUTHOR_NAME", "other-b"), ("GIT_AUTHOR_EMAIL", other),
                     ("GIT_COMMITTER_NAME", "other-b"), ("GIT_COMMITTER_EMAIL", other)):
            with self.subTest(var=k):
                run = FakeRun(self.ws)
                rc, out, _ = self.run_main(run, environ=dict(IDENT, **{k: v}))
                self.refused(run, rc, out, k)

    def test_protected_branch_refused_even_with_record(self):
        for branch in ("agent", "main"):
            with self.subTest(branch=branch):
                run = FakeRun(self.ws, branch=branch)
                rc, out, _ = self.run_main(run, environ=self.NOENV)
                self.refused(run, rc, out, branch)


class RealGitTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.home = os.path.join(d, "home")
        os.makedirs(self.home)
        self.env = dict(IDENT, PATH=os.environ.get("PATH", "/usr/bin"), HOME=self.home,
                        XDG_CONFIG_HOME=os.path.join(self.home, ".config"), GIT_CONFIG_NOSYSTEM="1")
        self.ws = os.path.join(d, "demo_ws")
        src = os.path.join(self.ws, "src")
        os.makedirs(src)
        self.git(src, "init", "-q", "-b", "agent")
        self.git(src, "commit", "-q", "--allow-empty", "-m", "init")
        self.wt = os.path.join(self.ws, "worktree", "303", "x")
        self.git(src, "worktree", "add", "-q", "-b", "feat/303-x", self.wt)
        os.makedirs(os.path.join(self.ws, ".box"))

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", cwd, *args], env=self.env, capture_output=True, text=True, check=True).stdout

    def commit(self, text, name):
        p = os.path.join(self.ws, ".box", name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = commit_tdd.main(["--worktree", self.wt, "--message-file", p], environ=dict(self.env))
        return rc, out.getvalue()

    def test_bats_red_requires_staged_names_and_lists_choices(self):
        path = "test/bats/unit/a_spec.bats"
        target = os.path.join(self.wt, path)
        os.makedirs(os.path.dirname(target))
        with open(target, "w", encoding="utf-8") as f:
            f.write('@test "name A" { false; }\n@test "name B（本機）" { false; }\n')
        self.git(self.wt, "add", path)
        with open(target, "a", encoding="utf-8") as f:
            f.write('@test "name C" { false; }\n')
        message = f"""test(bats): red — 核對名稱（#303）

指令：
  just test bats-path {path}

失敗輸出摘要：
  not ok 1 name C

為何因預期原因失敗：
  功能尚未實作。

對應 seam：a.sh
"""
        before = self.git(self.wt, "rev-parse", "HEAD")
        rc, out = self.commit(message, "red.txt")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.git(self.wt, "rev-parse", "HEAD"), before)
        reason = json.loads(out)["reason"]
        self.assertIn("name A", reason)
        self.assertIn("name B（本機）", reason)
        rc, out = self.commit(message.replace("name C", "name B（本機）"), "red.txt")
        self.assertEqual(rc, 0, out)

    def test_bats_red_refuses_notes_and_any_unknown_name(self):
        for index, (summary, expected) in enumerate((
            ("not ok 1 name A（沒有對應的步驟）", 2),
            ("not ok 1 name A\n  not ok 2 name C", 2),
            ("not ok 1 name A in 7ms", 0),
        )):
            with self.subTest(summary=summary):
                path = f"test/bats/unit/case{index}_spec.bats"
                target = os.path.join(self.wt, path)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "w", encoding="utf-8") as f:
                    f.write('@test "name A" { false; }\n@test "name B（本機）" { false; }\n')
                self.git(self.wt, "add", path)
                before = self.git(self.wt, "rev-parse", "HEAD")
                rc, out = self.commit(
                    "test(bats): red — 核對名稱（#303）\n\n"
                    f"指令：\n  just test bats-path {path}\n\n"
                    f"失敗輸出摘要：\n  {summary}\n\n"
                    "為何因預期原因失敗：\n  功能尚未實作。\n\n對應 seam：a.sh\n", "red.txt")
                self.assertEqual(rc, expected, out)
                if expected:
                    self.assertEqual(self.git(self.wt, "rev-parse", "HEAD"), before)
                    self.assertIn("name B（本機）", json.loads(out)["reason"])
                    self.git(self.wt, "rm", "-q", "-f", path)

    def commit_bats_timing_name(self, summary):
        path = "test/bats/unit/a_spec.bats"
        target = os.path.join(self.wt, path)
        os.makedirs(os.path.dirname(target))
        with open(target, "w", encoding="utf-8") as f:
            f.write('@test "finish in 7ms" { false; }\n')
        self.git(self.wt, "add", path)
        return self.commit(
            "test(bats): red — 核對名稱（#303）\n\n"
            f"指令：\n  just test bats-path {path}\n\n"
            f"失敗輸出摘要：\n  not ok 1 {summary}\n\n"
            "為何因預期原因失敗：\n  功能尚未實作。\n\n對應 seam：a.sh\n", "red.txt")

    def test_bats_red_rejects_truncated_timing_name(self):
        before = self.git(self.wt, "rev-parse", "HEAD")
        rc, out = self.commit_bats_timing_name("finish")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.git(self.wt, "rev-parse", "HEAD"), before)
        self.assertIn("finish in 7ms", json.loads(out)["reason"])

    def test_bats_red_accepts_timing_after_full_name(self):
        rc, out = self.commit_bats_timing_name("finish in 7ms in 5ms")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out.splitlines()[0])["status"], "committed")

    def test_bats_red_accepts_timing_like_full_name(self):
        rc, out = self.commit_bats_timing_name("finish in 7ms")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out.splitlines()[0])["status"], "committed")

    def test_refuse_staged_merge_in_linked_worktree(self):
        src = os.path.join(self.ws, "src")
        with open(os.path.join(src, "base.txt"), "w", encoding="utf-8") as f:
            f.write("base\n")
        self.git(src, "add", "base.txt")
        self.git(src, "commit", "-qm", "base")
        before = self.git(self.wt, "rev-parse", "HEAD")
        self.git(self.wt, "merge", "--no-ff", "--no-commit", "agent")
        pending = self.git(self.wt, "rev-parse", "--verify", "MERGE_HEAD")
        staged = self.git(self.wt, "write-tree")
        rc, out = self.commit(GREEN, "green.txt")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.git(self.wt, "rev-parse", "HEAD"), before)
        self.assertEqual(self.git(self.wt, "rev-parse", "--verify", "MERGE_HEAD"), pending)
        self.assertEqual(self.git(self.wt, "write-tree"), staged)

    def test_red_then_green_multiline_messages_land_intact(self):
        case = os.path.join(self.wt, "herdr-tracks/tests/test_commit_tdd.py")
        os.makedirs(os.path.dirname(case))
        with open(case, "w", encoding="utf-8") as f:
            f.write("x = 1\n")
        self.git(self.wt, "add", "herdr-tracks/tests/test_commit_tdd.py")
        rc, out = self.commit(RED + "# git 註解行不進歷史\n", "red.txt")
        self.assertEqual(rc, 0, out)
        body = self.git(self.wt, "log", "-1", "--format=%B")
        self.assertEqual(body.strip(), RED.strip())
        self.assertEqual(self.git(self.wt, "log", "-1", "--format=%an <%ae>|%cn <%ce>").strip(),
                         f"{NAME} <{EMAIL}>|{NAME} <{EMAIL}>")
        rc, out = self.commit(GREEN, "green.txt")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.git(self.wt, "rev-list", "--count", "HEAD").strip(), "2")


if __name__ == "__main__":
    unittest.main()
