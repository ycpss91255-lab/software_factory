import test_red_conflict as red
from test_merge_base import BLD, BLD_EMAIL, RED_MSG, Repo, commit_tdd


class RedConflictGuardTest(Repo):
    path = red.RedConflictTest.path
    common = red.RedConflictTest.common
    ours = red.RedConflictTest.ours
    theirs = red.RedConflictTest.theirs
    both = red.RedConflictTest.both
    start = red.RedConflictTest.start
    stage = red.RedConflictTest.stage
    handoff = red.RedConflictTest.handoff

    def assert_refused(self):
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(self.head(), self.before)

    def test_writer_cannot_drop_feature_assertion(self):
        self.start()
        self.stage(self.path, self.both.replace("    assert 2 == 2\n", ""))
        self.assert_refused()

    def test_writer_cannot_loosen_an_assertion(self):
        self.start()
        self.stage(self.path, self.both.replace("assert 3 == 3", "assert True"))
        self.assert_refused()

    def test_writer_cannot_edit_a_clean_product_file(self):
        self.start()
        self.stage(self.path, self.both)
        self.stage("x.py", "y = 2\n")
        self.assert_refused()

    def test_writer_cannot_edit_a_test_outside_the_red_files(self):
        self.start()
        self.stage(self.path, self.both)
        self.stage("tests/test_other.py", "def test_other():\n    assert True\n")
        self.assert_refused()

    def test_builder_cannot_resolve_the_red_conflict_without_a_writer(self):
        self.start()
        commit_tdd.write_record(self.ws, 582, BLD, BLD, BLD_EMAIL, self.cfg, role="builder", base="agent")
        self.stage(self.path, self.both)
        self.assert_refused()

    def test_base_rewrite_in_a_conflicting_red_test_completes(self):
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('test_writer = "tw-acct"\n')
        old = "def helper():\n    return 1\n"
        new = "def helper(value=1):\n    return value\n"
        self.advance_base(self.path, old + self.common)
        self.git(self.wt, "merge", "--no-ff", "--no-edit", "origin/agent")
        self.put(self.wt, self.path, old + self.common + self.ours)
        self.commit(self.wt, RED_MSG)
        self.advance_base(self.path, new + self.common + self.theirs)
        before = self.head()
        target = self.git(self.wt, "rev-parse", "origin/agent")
        rc, res, text = self.main()
        self.assertEqual(rc, 3, text)
        self.assertEqual(res["files"], [self.path])
        commit_tdd.write_record(self.ws, 582, "tw-acct", "tw-acct", "77+tw-acct@users.noreply.github.com",
                                self.cfg, role="test_writer", base="agent")
        resolved = new + self.common + self.ours + self.theirs
        self.stage(self.path, resolved)
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(self.head(), before)
        commit_tdd.write_record(self.ws, 582, BLD, BLD, BLD_EMAIL, self.cfg, role="builder", base="agent")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged")
        self.assertEqual(self.parents(), [before, target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), resolved.strip())
