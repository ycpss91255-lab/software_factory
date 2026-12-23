from pathlib import Path

import _paths  # noqa: F401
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
        script = Path(self.wt, SCRIPT)
        script.parent.mkdir(parents=True)
        script.touch()

    def test_writer_cannot_include_runner_in_red(self):
        self.role_record("test_writer", TW, TW_EMAIL)
        run = ExistingFiles(self.ws, ("tests/test_x.py", SCRIPT))
        rc, out, _ = self.run_main(run, environ=NOENV)
        self.refused(run, rc, out, SCRIPT)

    def test_builder_exception_is_limited_to_unlocked_scripts(self):
        self.role_record("builder", BLD, BLD_EMAIL)
        self.write(self.msg, GREEN)
        link = Path(self.wt, "script/test/link.sh")
        target = Path(self.wt, "tests/unit.sh")
        target.parent.mkdir(exist_ok=True)
        target.touch()
        link.symlink_to(target)
        for names, locked in (
            ((SCRIPT,), True),
            (("script/test/link.sh",), False),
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
