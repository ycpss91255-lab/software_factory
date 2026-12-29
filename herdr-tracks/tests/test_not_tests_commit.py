import json
import unittest
from pathlib import Path

import _paths  # noqa: F401
import test_commit_tdd as tdd
from test_commit_red_lock import LogRun, RED_MSG, log_entry
from test_commit_roles import BLD, BLD_EMAIL, NOENV, TW, TW_EMAIL, RoleBase
from test_commit_tdd import GREEN

SCRIPT = "script/test/test.sh"


class ExistingFiles(LogRun):
    def __call__(self, argv, **kwargs):
        if "--diff-filter=A" in argv:
            return 0, "", ""
        return super().__call__(argv, **kwargs)


class DeclaredDirectory(RoleBase):
    def setUp(self):
        super().setUp()
        with open(self.cfg, "a", encoding="utf-8") as stream:
            stream.write('[test]\nnot_tests = ["script/test/"]\n')

    def test_invalid_declaration_returns_refused_json(self):
        self.write(self.cfg, f'[forge.accounts]\nbuilder = "{BLD}"\n[test]\nnot_tests = ["../tests/"]\n')
        self.role_record("builder", BLD, BLD_EMAIL)
        self.write(self.msg, GREEN)
        run = ExistingFiles(self.ws, (SCRIPT,))
        rc, out, err = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, "not_tests")
        self.assertNotIn("Traceback", out + err)

    def test_writer_cannot_include_runner_in_red(self):
        self.role_record("test_writer", TW, TW_EMAIL)
        run = ExistingFiles(self.ws, ("tests/test_x.py", SCRIPT))
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, SCRIPT)

    def test_builder_exception_is_limited_to_unlocked_scripts(self):
        self.role_record("builder", BLD, BLD_EMAIL)
        self.write(self.msg, GREEN)
        for names, locked in (
            ((SCRIPT,), True),
            (("Script/test/test.sh",), False),
            (("tests/unit.sh", SCRIPT), False),
            *((("script/test/" + name,), False) for name in ("test_a.py", "a_test.py", "a.bats")),
        ):
            with self.subTest(names=names, locked=locked):
                log = log_entry(RED_MSG, [SCRIPT]) if locked else ""
                run = ExistingFiles(self.ws, names, log=log)
                rc, out, _ = self.run_main(run, environ=NOENV)
                self.refused(run, rc, out, names[0])
        run = ExistingFiles(self.ws, (SCRIPT,))
        rc, out, err = self.run_main(run, environ=NOENV)
        self.assertEqual(rc, 0, out + err)


class BuilderGit(unittest.TestCase):
    git = tdd.RealGitTest.git
    commit = tdd.RealGitTest.commit

    def setUp(self):
        tdd.RealGitTest.setUp(self)
        self.cfg = Path(self.ws, "cfg.toml")
        self.cfg.write_text(f'[forge.accounts]\nbuilder = "{BLD}"\n[test]\nnot_tests = ["script/test/"]\n',
                            encoding="utf-8")
        RoleBase.role_record(self, "builder", BLD, BLD_EMAIL, str(self.cfg))
        Path(self.wt, "script/test").mkdir(parents=True)

    def baseline(self):
        self.git(self.wt, "add", ".")
        self.git(self.wt, "commit", "-qm", "baseline")
        self.git(self.wt, "update-ref", "refs/remotes/origin/agent", "HEAD")

    def test_builder_can_commit_existing_chinese_runner(self):
        runner = Path(self.wt, "script/test/執行.sh")
        runner.touch()
        self.git(self.wt, "config", "core.quotePath", "true")
        self.baseline()
        runner.write_text("exit 0\n", encoding="utf-8")
        self.git(self.wt, "add", ".")
        rc, out = self.commit(GREEN, "green.txt")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out.splitlines()[0])["status"], "committed")

    def test_rejects_test_modified_through_link(self):
        target = Path(self.wt, "test/a.py")
        target.parent.mkdir()
        target.touch()
        link = Path(self.wt, "script/test/link")
        link.symlink_to("../../test/a.py")
        self.baseline()
        link.write_text("assert False\n", encoding="utf-8")
        self.git(self.wt, "add", ".")
        rc, out = self.commit(GREEN, "green.txt")
        self.assertEqual(rc, 2, out)
        result = json.loads(out)
        self.assertEqual(result["status"], "refused")
        self.assertIn("test/a.py", result["reason"])
