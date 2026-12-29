import unittest
from pathlib import Path

import _paths  # noqa: F401
import test_commit_roles as roles
import test_commit_tdd as tdd


class RedDeletionTest(unittest.TestCase):
    git = tdd.RealGitTest.git
    commit = tdd.RealGitTest.commit

    def setUp(self):
        roles.ExistingTestPermissions.setUp(self)

    def test_red_cannot_remove_one_of_two_tests_in_place(self):
        kept = self.case.read_text(encoding="utf-8")
        self.case.write_text(kept + "def test_total(): assert total() == 3\n", encoding="utf-8")
        self.git(self.wt, "commit", "-qam", "two cases")
        self.git(self.wt, "update-ref", "refs/remotes/origin/agent", "HEAD")
        roles.ExistingTestPermissions.stage_writer_deletion(self)
        self.case.write_text(kept, encoding="utf-8")
        self.git(self.wt, "add", "tests/test_old.py")
        rc, out = self.commit(tdd.RED, "red.txt")
        self.assertEqual(rc, 2, out)

    def test_red_cannot_swap_an_existing_test_method_for_a_new_one(self):
        body = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_old(self):\n        self.assertEqual(number(), 1)\n"
        self.case.write_text(body, encoding="utf-8")
        self.git(self.wt, "commit", "-qam", "method case")
        self.git(self.wt, "update-ref", "refs/remotes/origin/agent", "HEAD")
        roles.ExistingTestPermissions.stage_writer_deletion(self)
        self.case.write_text(body.replace("test_old", "test_new").replace("number(), 1", "total(), 3"), encoding="utf-8")
        self.git(self.wt, "add", "tests/test_old.py")
        rc, out = self.commit(tdd.RED, "red.txt")
        self.assertEqual(rc, 2, out)
        rc, out = self.commit("test(x): premise — 汰換舊編號案例（#303）\n\n原因：舊編號已不屬於驗收標準。", "swap.txt")
        self.assertEqual(rc, 0, out)

    def test_red_with_a_new_test_cannot_delete_an_existing_test(self):
        roles.ExistingTestPermissions.stage_writer_deletion(self)
        Path(self.wt, "tests").mkdir(exist_ok=True)
        Path(self.wt, "tests/test_new.py").write_text("def test_new(): assert total() == 3\n", encoding="utf-8")
        self.git(self.wt, "add", "tests/test_new.py")
        rc, out = self.commit(tdd.RED, "red.txt")
        self.assertEqual(rc, 2, out)


if __name__ == "__main__":
    unittest.main()
