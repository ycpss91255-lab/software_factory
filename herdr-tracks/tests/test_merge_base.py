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
import merge_base  # noqa: E402

BLD = "builder-a"
BLD_EMAIL = "42+builder-a@users.noreply.github.com"
RED_MSG = "test(x): red — a（#582）\n\n本文\n"
GREEN_MSG = "feat(x): a（#582）\n\nRed: abc1234\n"


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.ws = os.path.join(self.tmp, "ws")
        self.src = os.path.join(self.ws, "src")
        self.origin = os.path.join(self.tmp, "origin.git")
        self.wt = os.path.join(self.ws, "worktree", "582", "x")
        self.environ = {"PATH": os.environ.get("PATH", "/usr/bin"), "HOME": self.home}
        self.git(self.tmp, "init", "-q", "--bare", "-b", "agent", self.origin)
        self.git(self.tmp, "init", "-q", "-b", "agent", self.src)
        self.put(self.src, "a.txt", "a1\na2\na3\n")
        self.put(self.src, "b.txt", "b1\n")
        self.put(self.src, "tests/test_x.py", "x = 0\n")
        self.commit(self.src, "chore: base（#1）")
        self.git(self.src, "remote", "add", "origin", self.origin)
        self.git(self.src, "push", "-q", "origin", "agent")
        self.git(self.src, "fetch", "-q", "origin")
        self.git(self.src, "worktree", "add", "-q", "-b", "feat/582-x", self.wt, "origin/agent")
        self.put(self.wt, "tests/test_x.py", "x = 1\n")
        self.commit(self.wt, RED_MSG)
        self.put(self.wt, "x.py", "y = 1\n")
        self.commit(self.wt, GREEN_MSG)
        self.cfg = os.path.join(self.tmp, "cfg.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(f'[forge.accounts]\nbuilder = "{BLD}"\n')
        commit_tdd.write_record(self.ws, 582, BLD, BLD, BLD_EMAIL, self.cfg, role="builder", base="agent")

    def git(self, cwd, *args):
        env = {**self.environ, "GIT_CONFIG_NOSYSTEM": "1"}
        p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                            *args], cwd=cwd, env=env, capture_output=True, text=True)
        if p.returncode != 0:
            raise AssertionError(f"git {args} 失敗：{p.stderr}")
        return p.stdout.strip()

    def put(self, root, rel, text):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, root, msg):
        self.git(root, "add", "-A")
        self.git(root, "commit", "-q", "-m", msg)

    def advance_base(self, rel, text, msg="chore: base 前進（#2）"):
        self.put(self.src, rel, text)
        self.commit(self.src, msg)
        self.git(self.src, "push", "-q", "origin", "agent")
        self.git(self.wt, "fetch", "-q", "origin")

    def main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = merge_base.main(["--worktree", self.wt, *extra], environ=self.environ)
        lines = out.getvalue().splitlines()
        return rc, (json.loads(lines[0]) if lines else {}), out.getvalue() + err.getvalue()

    def head(self):
        return self.git(self.wt, "rev-parse", "HEAD")

    def parents(self, rev="HEAD"):
        return self.git(self.wt, "rev-list", "--parents", "-n", "1", rev).split()[1:]

    def merging(self):
        return subprocess.run(["git", "-C", self.wt, "rev-parse", "-q", "--verify", "MERGE_HEAD"],
                              capture_output=True, text=True).returncode == 0


class CleanMergeTest(Repo):
    def test_clean_merge_creates_a_merge_commit_with_the_fixed_subject_and_recorded_identity(self):
        self.advance_base("b.txt", "b1\nb2\n")
        before = self.head()
        target = self.git(self.wt, "rev-parse", "origin/agent")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged", text)
        self.assertEqual(self.parents(), [before, target])
        subject = self.git(self.wt, "log", "-1", "--format=%s")
        self.assertEqual(subject, "Merge remote-tracking branch 'origin/agent' into feat/582-x")
        self.assertEqual(res["sha"], self.head())
        who = self.git(self.wt, "log", "-1", "--format=%an|%ae|%cn|%ce")
        self.assertEqual(who, f"{BLD}|{BLD_EMAIL}|{BLD}|{BLD_EMAIL}")
        self.assertFalse(self.merging())
        with open(os.path.join(self.wt, "b.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "b1\nb2\n")

    def test_already_up_to_date_makes_no_commit(self):
        before = self.head()
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "up_to_date", text)
        self.assertEqual(self.head(), before)

    def test_arguments_other_than_worktree_are_refused(self):
        for extra in (["--base", "origin/main"], ["--no-verify"], ["--work", "x"]):
            with self.subTest(extra=extra):
                rc, res, text = self.main(*extra)
                self.assertEqual(rc, 2, text)
                self.assertEqual(res["status"], "refused")


if __name__ == "__main__":
    unittest.main()
