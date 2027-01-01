import json
import os
import re
import unittest

import _paths  # noqa: F401
import commit_tdd  # noqa: E402
from test_commit_roles import BLD, BLD_EMAIL, NOENV, TW, TW_EMAIL, RoleBase, StagedRun  # noqa: E402
from test_commit_tdd import GREEN, RED  # noqa: E402
import test_red_by_tester_chain as chain  # noqa: E402

RED_MSG = "test(x): red — a（#303）\n\n本文\n"
GREEN_MSG = "feat(x): a（#303）\n\nRed: abc1234\n"


def log_entry(msg, files):
    return "\x1e" + msg + "\x1f\n" + "".join(f + "\n" for f in files)


class LogRun(StagedRun):
    def __init__(self, ws, names, log="", log_rc=0, **kw):
        super().__init__(ws, names=names, **kw)
        self.log, self.log_rc = log, log_rc

    def __call__(self, argv, cwd=None, env=None, input=None):
        if "log" in argv:
            self.calls.append({"argv": list(argv), "env": dict(env) if env is not None else None, "input": input})
            log = self.log
            if "-z" in argv:
                log = re.sub(r"\x1f\n([^\x1e]*)", lambda m: "\x1f\0\n" + m[1].replace("\n", "\0"), log)
            return (0, log, "") if self.log_rc == 0 else (self.log_rc, "", "fatal: bad revision")
        return super().__call__(argv, cwd=cwd, env=env, input=input)

    def log_calls(self):
        return [c["argv"] for c in self.calls if "log" in c["argv"]]


class BuilderRedLockTest(RoleBase):
    def setUp(self):
        super().setUp()
        self.write(self.msg, GREEN)
        self.log = (log_entry(RED_MSG, ["herdr-tracks/tests/test_x.py"])
                    + log_entry(GREEN_MSG, ["herdr-tracks/use/x.py"]))

    def record(self, role, login, email, base="agent"):
        path = commit_tdd.write_record(self.ws, 303, login, login, email, self.cfg, role=role)
        if base:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
            rec["base"] = base
            with open(path, "w", encoding="utf-8") as f:
                json.dump(rec, f)
        return path

    def builder_record(self, base="agent"):
        return self.record("builder", BLD, BLD_EMAIL, base)

    def test_builder_staging_a_red_commit_test_file_is_refused_at_commit_time(self):
        self.builder_record()
        run = LogRun(self.ws, ("herdr-tracks/use/x.py", "herdr-tracks/tests/test_x.py"), log=self.log)
        rc, out, _ = self.run_main(run, environ=NOENV)
        res = self.refused(run, rc, out, "herdr-tracks/tests/test_x.py")
        self.assertIn("#428", res["reason"])

    def test_builder_staging_other_files_commits(self):
        self.builder_record()
        run = LogRun(self.ws, ("herdr-tracks/use/x.py", "herdr-tracks/tests/test_other.py"), log=self.log)
        rc, out, err = self.run_main(run, environ=NOENV)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(run.commits()), 1)

    def test_red_commits_are_read_from_the_branch_since_the_recorded_base(self):
        self.builder_record(base="milestone/v1.2.0")
        run = LogRun(self.ws, ("herdr-tracks/use/x.py",), log=self.log)
        rc, out, err = self.run_main(run, environ=NOENV)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(run.log_calls()), 1)
        argv = run.log_calls()[0]
        self.assertIn("origin/milestone/v1.2.0..HEAD", argv)
        self.assertIn("--no-merges", argv)
        self.assertIn("--no-renames", argv)

    def test_builder_record_without_base_is_refused(self):
        self.builder_record(base=None)
        run = LogRun(self.ws, ("herdr-tracks/use/x.py",), log=self.log)
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, "base")

    def test_unreadable_branch_history_is_refused(self):
        self.builder_record()
        run = LogRun(self.ws, ("herdr-tracks/use/x.py",), log_rc=128)
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, "紅燈")

    def test_test_writer_commits_are_not_checked_against_red_commits(self):
        self.record("test_writer", TW, TW_EMAIL)
        self.write(self.msg, RED.replace("test_commit_tdd.py", "test_x.py"))
        run = LogRun(self.ws, ("herdr-tracks/tests/test_x.py",), log=self.log)
        rc, out, err = self.run_main(run, environ=NOENV)
        self.assertEqual(rc, 0, out + err)


class LeadRecordsBaseTest(unittest.TestCase):
    def test_lead_records_the_base_branch_in_the_identity_record(self):
        t = chain.WriterStageTest()
        t.tmp = _paths.tmpdir()
        r, _, _, _ = t.run_chain()
        with open(commit_tdd.record_path(r.ws, r.n), encoding="utf-8") as f:
            rec = json.load(f)
        self.assertEqual((rec["role"], rec.get("base")), ("builder", r.base))
        self.assertTrue(r.base)


if __name__ == "__main__":
    unittest.main()
