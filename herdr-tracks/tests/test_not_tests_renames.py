import contextlib
import io
from pathlib import Path

import test_not_tests_checks as checks
from test_not_tests_checks import refactor_check


class RefactorRenames(checks.unittest.TestCase):
    setUp = checks.PathChecks.setUp

    def check(self, base):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = refactor_check.main(["--repo", self.repo.wt, f"{base}..HEAD"])
        return rc, out.getvalue()

    def test_refactor_rejects_test_moved_into_declared_directory(self):
        self.repo.write("tests/old.sh", "exit 0\n", self.repo.wt)
        base = self.repo.commit("chore: 既有測試（#1）", self.repo.wt)
        moved = Path(self.repo.wt, "script/test/new.sh")
        moved.parent.mkdir(parents=True)
        Path(self.repo.wt, "tests/old.sh").rename(moved)
        self.repo.commit("refactor(x): 搬移（REFACTOR）（#1）", self.repo.wt)
        rc, out = self.check(base)
        self.assertEqual(rc, 1, out)
        self.assertIn("tests/old.sh", out)

    def test_refactor_rejects_test_names_in_declared_directory(self):
        for name in ("test_a.py", "a_test.py", "a.bats"):
            with self.subTest(name=name):
                base = self.repo.git("rev-parse", "HEAD", cwd=self.repo.wt)
                self.repo.write("script/test/" + name, "x\n", self.repo.wt)
                self.repo.write(checks.SCRIPT, name, self.repo.wt)
                self.repo.commit("refactor(x): 整理（REFACTOR）（#1）", self.repo.wt)
                rc, out = self.check(base)
                self.assertEqual(rc, 1, out)
                self.assertIn(name, out)
                self.assertNotIn(checks.SCRIPT, out)
