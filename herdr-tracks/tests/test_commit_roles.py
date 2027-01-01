import json
import os
import unittest
from pathlib import Path

import _paths  # noqa: F401
import commit_tdd  # noqa: E402
import test_commit_tdd as tdd
from test_commit_tdd import GREEN, RED, Base, FakeRun  # noqa: E402

TW = "tw-acct"
TW_EMAIL = "77+tw-acct@users.noreply.github.com"
BLD = "builder-a"
BLD_EMAIL = "42+builder-a@users.noreply.github.com"
NOENV = {"PATH": "/usr/bin"}


class StagedRun(FakeRun):
    def __init__(self, ws, names=("herdr-tracks/tests/test_commit_tdd.py",), **kw):
        super().__init__(ws, **kw)
        self.names = list(names)

    def __call__(self, argv, cwd=None, env=None, input=None):
        if "log" in argv:
            self.calls.append({"argv": list(argv), "env": dict(env) if env is not None else None, "input": input})
            return 0, "", ""
        if "--name-only" in argv and "--cached" in argv:
            self.calls.append({"argv": list(argv), "env": dict(env) if env is not None else None, "input": input})
            end = "\0" if "-z" in argv else "\n"
            return 0, "".join(n + end for n in self.names), ""
        return super().__call__(argv, cwd=cwd, env=env, input=input)


class RoleBase(Base):
    def setUp(self):
        super().setUp()
        self.cfg = self.write(os.path.join(self.ws, "cfg.toml"),
                              f'[forge.accounts]\nbuilder = "{BLD}"\ntest_writer = "{TW}"\n')

    def role_record(self, role, login, email, config=None):
        path = commit_tdd.write_record(self.ws, 303, login, login, email, config or self.cfg, role=role)
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        rec["base"] = "agent"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        return path


class ExistingTestPermissions(unittest.TestCase):
    git = tdd.RealGitTest.git
    commit = tdd.RealGitTest.commit

    def setUp(self):
        tdd.RealGitTest.setUp(self)
        self.cfg = os.path.join(self.ws, "cfg.toml")
        Path(self.cfg).write_text(f'[forge.accounts]\nbuilder = "{BLD}"\ntest_writer = "{TW}"\n', encoding="utf-8")
        self.case = Path(self.wt, "tests/test_old.py")
        self.case.parent.mkdir()
        self.case.write_text("def test_old(): assert number() == 1\n", encoding="utf-8")
        self.git(self.wt, "add", ".")
        self.git(self.wt, "commit", "-qm", "baseline")
        self.git(self.wt, "update-ref", "refs/remotes/origin/agent", "HEAD")

    def stage_writer_deletion(self):
        RoleBase.role_record(self, "test_writer", TW, TW_EMAIL)
        for key in tdd.IDENT.keys() - {"PATH"}:
            self.env[key] = TW_EMAIL if key.endswith("EMAIL") else TW
        self.case.unlink()
        self.git(self.wt, "add", "-u")

    def test_writer_cannot_disguise_deletion_only_as_red(self):
        self.stage_writer_deletion()
        rc, out = self.commit(RED, "red.txt")
        self.assertEqual(rc, 2, out)

    def test_writer_deletion_requires_premise_reason(self):
        self.stage_writer_deletion()
        subject = "test(x): premise — 移除舊編號案例（#303）"
        rc, out = self.commit(subject, "delete.txt")
        self.assertEqual(rc, 2, out)
        rc, out = self.commit(subject + "\n\n原因：舊編號已不屬於驗收標準。", "delete.txt")
        self.assertEqual(rc, 0, out)

    def test_non_writers_cannot_change_existing_expectation_in_green(self):
        self.case.write_text("def test_old(): assert number() == 2\n", encoding="utf-8")
        self.git(self.wt, "add", "-u")
        for role in ("builder", "reviewer"):
            with self.subTest(role=role):
                RoleBase.role_record(self, role, BLD, BLD_EMAIL)
                rc, out = self.commit(GREEN, "green.txt")
                self.assertEqual(rc, 2, out)


class TestWriterIdentityTest(RoleBase):
    def test_test_writer_record_commits_red_with_test_writer_identity(self):
        self.role_record("test_writer", TW, TW_EMAIL)
        run = StagedRun(self.ws)
        rc, out, err = self.run_main(run, environ=NOENV)
        self.assertEqual(rc, 0, out + err)
        [c] = run.commits()
        self.assertEqual((c["env"]["GIT_AUTHOR_NAME"], c["env"]["GIT_AUTHOR_EMAIL"]), (TW, TW_EMAIL))

    def test_test_writer_record_not_matching_config_test_writer_refused(self):
        self.role_record("test_writer", BLD, BLD_EMAIL)
        run = StagedRun(self.ws)
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, "test_writer")

    def test_unknown_role_refused(self):
        self.role_record("reviewer", TW, TW_EMAIL)
        run = StagedRun(self.ws)
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out)


class BuilderRedTest(RoleBase):
    def test_builder_role_record_refuses_a_red_commit(self):
        self.role_record("builder", BLD, BLD_EMAIL)
        run = StagedRun(self.ws)
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, "紅燈")

    def test_builder_role_record_commits_green(self):
        self.role_record("builder", BLD, BLD_EMAIL)
        self.write(self.msg, GREEN)
        run = StagedRun(self.ws, names=("herdr-tracks/use/x.py",))
        rc, out, err = self.run_main(run, environ=NOENV)
        self.assertEqual(rc, 0, out + err)


class TestWriterScopeTest(RoleBase):
    def setUp(self):
        super().setUp()
        self.role_record("test_writer", TW, TW_EMAIL)

    def test_test_writer_refuses_a_green_commit(self):
        self.write(self.msg, GREEN)
        run = StagedRun(self.ws)
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, "紅燈")

    def test_test_writer_refuses_staged_implementation_files(self):
        run = StagedRun(self.ws, names=("herdr-tracks/tests/test_x.py", "herdr-tracks/use/x.py"))
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, "herdr-tracks/use/x.py")

    def test_test_writer_commits_red_with_only_test_files(self):
        run = StagedRun(self.ws, names=("herdr-tracks/tests/test_commit_tdd.py", "pkg/y_test.go"))
        rc, out, err = self.run_main(run, environ=NOENV)
        self.assertEqual(rc, 0, out + err)


if __name__ == "__main__":
    unittest.main()
