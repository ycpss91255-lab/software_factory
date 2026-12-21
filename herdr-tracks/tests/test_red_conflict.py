from test_merge_base import BLD, BLD_EMAIL, GREEN_MSG, RED_MSG, Repo, commit_tdd


class RedConflictTest(Repo):
    path = "tests/test_shared.py"
    common = "def test_common():\n    assert 1 == 1\n"
    ours = "\ndef test_feature():\n    assert 2 == 2\n    assert 3 == 3\n"
    theirs = "\ndef test_base():\n    assert 4 == 4\n    assert 5 == 5\n"
    both = common + ours + theirs

    def test_writer_cannot_shadow_feature_test_with_base_test(self):
        self.theirs = self.theirs.replace("test_base", "test_feature")
        self.start()
        self.stage(self.path, self.common + self.ours + self.theirs)
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(self.head(), self.before)

    def test_writer_can_combine_both_sides_in_one_test(self):
        self.theirs = self.theirs.replace("test_base", "test_feature")
        self.start()
        self.both = self.common + self.ours + "    assert 4 == 4\n    assert 5 == 5\n"
        self.handoff()
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged")
        self.assertEqual(self.parents(), [self.before, self.target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), self.both.strip())

    def test_writer_cannot_drop_base_assertion(self):
        self.start()
        self.stage(self.path, self.both.replace("    assert 4 == 4\n", ""))
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(self.head(), self.before)

    def test_writer_cannot_resolve_product(self):
        self.start(mixed=True)
        self.stage(self.path, self.both)
        self.stage("a.txt", "ours\ntheirs\n")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(self.head(), self.before)

    def test_builder_cannot_replace_writer_blob(self):
        self.start()
        self.handoff()
        self.stage(self.path, self.both + "\ndef test_extra():\n    assert True\n")
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(self.head(), self.before)

    def start(self, mixed=False):
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('test_writer = "tw-acct"\n')
        self.advance_base(self.path, self.common)
        self.git(self.wt, "merge", "--no-ff", "--no-edit", "origin/agent")
        self.put(self.wt, self.path, self.common + self.ours)
        self.commit(self.wt, RED_MSG)
        if mixed:
            self.put(self.wt, "a.txt", "ours\n")
            self.commit(self.wt, GREEN_MSG)
            self.put(self.src, "a.txt", "theirs\n")
        self.advance_base(self.path, self.common + self.theirs)
        self.before = self.head()
        self.target = self.git(self.wt, "rev-parse", "origin/agent")
        rc, res, text = self.main()
        self.assertEqual(rc, 3, text)
        self.assertIn(self.path, res["files"])
        self.assertEqual(self.git(self.wt, "rev-parse", "MERGE_HEAD"), self.target)
        self.assertEqual(self.head(), self.before)
        commit_tdd.write_record(self.ws, 582, "tw-acct", "tw-acct", "77+tw-acct@users.noreply.github.com",
                                self.cfg, role="test_writer", base="agent")

    def stage(self, path, content):
        self.put(self.wt, path, content)
        self.git(self.wt, "add", path)

    def handoff(self):
        self.stage(self.path, self.both)
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertTrue(self.merging())
        self.assertEqual(self.head(), self.before)
        commit_tdd.write_record(self.ws, 582, BLD, BLD, BLD_EMAIL, self.cfg, role="builder", base="agent")

    def test_builder_finishes_writer_resolution(self):
        self.start(mixed=True)
        self.handoff()
        rc, res, text = self.main()
        self.assertEqual(rc, 3, text)
        self.assertEqual(res["files"], ["a.txt"])
        self.stage("a.txt", "ours\ntheirs\n")
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged")
        self.assertEqual(self.parents(), [self.before, self.target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), self.both.strip())
        self.assertEqual(self.git(self.wt, "log", "-1", "--format=%ce"), BLD_EMAIL)
