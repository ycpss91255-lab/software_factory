import json
import os
import unittest

import _paths  # noqa: F401
import commit_tdd  # noqa: E402
from test_commit_tdd import GREEN, RED, Base, FakeRun  # noqa: E402

TW = "tw-acct"
TW_EMAIL = "77+tw-acct@users.noreply.github.com"
BLD = "builder-a"
BLD_EMAIL = "42+builder-a@users.noreply.github.com"
NOENV = {"PATH": "/usr/bin"}


class StagedRun(FakeRun):
    def __init__(self, ws, names=("herdr-tracks/tests/test_x.py",), **kw):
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
        run = StagedRun(self.ws, names=("herdr-tracks/tests/test_x.py", "pkg/y_test.go"))
        rc, out, err = self.run_main(run, environ=NOENV)
        self.assertEqual(rc, 0, out + err)


if __name__ == "__main__":
    unittest.main()
