from pathlib import Path

from test_lead_run_wrong_stash_resume import (
    GOOD_BUILD, MARKER, OLD_TEST, RUNNING, WRONG, StashFixture, chain_drive, ok,
)


class WriterBackupTest(StashFixture):
    def verify_round(self):
        return self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)

    def test_completed_red_replaces_uncommitted_draft_without_hold(self):
        def draft():
            (self.root / "test_x.py").write_text(OLD_TEST.replace("[1]", "[1, 3]"))

        self.change = draft
        result = self.verify_round()
        self.assertFalse(result.get("blocker"), result.get("blocker"))
        self.assertEqual(len(self.seen), 1)
        self.assertEqual(self.seen[0]["test_x.py"], OLD_TEST.replace("[1]", "[1, 2]"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def mixed_changes(self):
        super().change()
        self.git("add", "impl.py")
        (self.root / "impl.py").write_text("questions = [1, 2, 3]\n")
        (self.root / "tests").mkdir()
        (self.root / "tests/helpers.py").write_text("draft_value = 731\n")
        self.git("add", "tests/helpers.py")
        (self.root / "pending_test.py").write_text("pending_value = 928\n")

    def test_mixed_backup_restores_only_product_changes(self):
        self.change = self.mixed_changes
        result = self.verify_round()
        self.assertEqual(self.states, ["", ""], result)
        self.assertEqual(len(self.seen), 1, result)
        self.assertEqual(self.git("show", ":impl.py"), "questions = [1, 2]\n")
        self.assertEqual(self.seen[0]["new.py"], f"{MARKER} = True\n")
        self.assertEqual(self.seen[0]["test_x.py"], OLD_TEST.replace("[1]", "[1, 2]"))
        self.assertEqual(self.seen[0]["impl.py"], "questions = [1, 2, 3]\n")
        self.assertEqual(self.git("status", "--porcelain", "-uall"), "MM impl.py\n?? new.py\n")

    def test_next_writer_receives_draft_paths_and_retained_backup_location(self):
        self.change = self.mixed_changes
        result = self.verify_round()
        self.assertEqual(len(self.seen), 1, result)
        task = self.drive.tasks["i7-codex-test-writer-r3"][0]
        box = Path(self.tmp) / "box"
        for name, content in (("tests/helpers.py", b"draft_value = 731"),
                              ("pending_test.py", b"pending_value = 928")):
            with self.subTest(name=name):
                self.assertTrue(name in task, f"任務缺少 {name}")
                copies = [p.relative_to(box) for p in box.rglob("*")
                          if p.is_file() and content in p.read_bytes()]
                self.assertTrue(copies, name)
                self.assertTrue(any(p.parts[0] in task for p in copies), copies)

    def test_product_conflict_hold_names_the_file(self):
        self.rewrite = self.conflicting_rewrite
        result = self.verify_round()
        self.assertEqual(self.seen, [], result)
        self.assertIn("還原失敗", result.get("blocker", ""))
        self.assertIn("impl.py", result["blocker"])

    def test_configured_product_under_tests_directory_is_restored_without_drafts(self):
        config = Path(self.tmp) / "cfg.toml"
        config.write_text('[test]\nnot_tests = ["tests/tools/"]\n')

        def change():
            self.mixed_changes()
            (self.root / "tests/tools").mkdir()
            (self.root / "tests/tools/build.py").write_text("build_value = 416\n")

        self.change = change
        runner = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)]))
        runner.config = str(config)
        result = runner.verify(7)
        self.assertEqual(self.states, ["", ""], result)
        self.assertEqual(len(self.seen), 1, result)
        self.assertEqual((self.root / "tests/tools/build.py").read_text(), "build_value = 416\n")
        self.assertEqual(self.git("status", "--porcelain", "-uall"),
                         "MM impl.py\n?? new.py\n?? tests/tools/build.py\n")

    def test_interrupted_writer_receives_the_same_draft_paths_after_restart(self):
        self.change = self.mixed_changes
        self.rewrite = lambda: None
        drive = chain_drive(builder=[WRONG])
        drive.script = {"test-writer-r3": [RUNNING], **drive.script}
        self.interrupt(self.runner(drive))
        result = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(len(self.seen), 1, result)
        task = self.drive.tasks["i7-codex-test-writer-r3"][0]
        self.assertEqual([name for name in ("tests/helpers.py", "pending_test.py") if name not in task], [])
        self.assertEqual(task, drive.tasks["i7-codex-test-writer-r3"][0])

    def test_staged_conflicts_name_every_conflicting_product_only(self):
        def change():
            super(WriterBackupTest, self).change()
            (self.root / "extra.py").write_text("limit = 2\n")
            self.git("add", "-A")

        def rewrite():
            (self.root / "extra.py").write_text("limit = 3\n")
            self.git("add", "extra.py")
            self.conflicting_rewrite()

        self.change = change
        self.rewrite = rewrite
        result = self.verify_round()
        self.assertEqual(self.seen, [], result)
        blocker = result.get("blocker", "")
        self.assertIn("還原失敗", blocker)
        self.assertEqual([name for name in ("impl.py", "extra.py", "new.py") if name in blocker],
                         ["impl.py", "extra.py"])
