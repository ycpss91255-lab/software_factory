import os
import unittest

from test_merge_base import BLD, BLD_EMAIL, RED_MSG, Repo, commit_tdd


class WriterConflictTest(Repo):
    path = "tests/test_shared.py"
    common = "def test_common():\n    assert 1 == 1\n"
    ours = "\ndef test_feature():\n    assert 2 == 2\n"
    theirs = "\ndef test_base():\n    assert 3 == 3\n"

    def start(self, message, base, feature=None):
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('test_writer = "tw-acct"\n')
        self.advance_base(self.path, self.common)
        self.git(self.wt, "merge", "--no-ff", "--no-edit", "origin/agent")
        self.put(self.wt, self.path, self.common + self.ours if feature is None else feature)
        self.commit(self.wt, message)
        self.advance_base(self.path, base)
        self.before = self.head()
        self.target = self.git(self.wt, "rev-parse", "origin/agent")

    def expect(self, code, state):
        rc, res, text = self.main()
        self.assertEqual((rc, res.get("status")), (code, state), text)
        return res

    def as_writer(self):
        commit_tdd.write_record(self.ws, 582, "tw-acct", "tw-acct", "77+tw-acct@users.noreply.github.com",
                                self.cfg, role="test_writer", base="agent")

    def as_builder(self):
        commit_tdd.write_record(self.ws, 582, BLD, BLD, BLD_EMAIL, self.cfg, role="builder", base="agent")

    def stage(self, content):
        self.put(self.wt, self.path, content)
        self.git(self.wt, "add", self.path)

    def test_builder_resolution_of_test_conflict_restores_pre_merge_state(self):
        self.start("chore: 同步資料（#582）", self.common + self.theirs)
        self.assert_builder_stopped(self.path, self.before)
        self.assertEqual(self.git(self.wt, "diff", "--name-only", "--diff-filter=U"), self.path)
        self.stage(self.common + self.ours + self.theirs)
        rc, _, text = self.main()
        self.assertNotEqual(rc, 0, text)
        self.assertEqual(self.head(), self.before)
        self.assertFalse(self.merging(), text)
        self.assertEqual(self.git(self.wt, "status", "--porcelain"), "")
        self.assertRegex(text, "tester|test_writer|寫測試")

    def test_builder_edit_after_writer_resolution_restores_pre_merge_state(self):
        self.start("chore: 同步資料（#582）", self.common + self.theirs)
        self.assert_builder_stopped(self.path, self.before)
        self.as_writer()
        self.stage(self.common + self.ours + self.theirs)
        self.expect(0, "resolved")
        self.as_builder()
        self.stage(self.common + self.ours)
        reason = self.expect(2, "refused")["reason"]
        self.assertEqual(self.head(), self.before)
        self.assertFalse(self.merging(), reason)
        self.assertEqual(self.git(self.wt, "status", "--porcelain"), "")
        self.assertRegex(reason, "tester|test_writer|寫測試")

    def assert_builder_edit_rolled_back(self):
        reason = self.expect(2, "refused")["reason"]
        self.assertEqual(self.head(), self.before)
        with self.subTest(check="rollback"):
            self.assertFalse(self.merging(), reason)
            self.assertEqual(self.git(self.wt, "status", "--porcelain"), "")
        with self.subTest(check="handoff"):
            self.assertRegex(reason, "tester|test_writer|寫測試")

    def test_unstaged_builder_edit_after_writer_handoff_rolls_back(self):
        self.start(RED_MSG, self.common + self.theirs)
        self.assert_builder_stopped(self.path, self.before)
        self.as_writer()
        self.stage(self.common + self.ours + self.theirs)
        self.expect(0, "resolved")
        self.as_builder()
        self.put(self.wt, self.path, self.common + self.ours)
        self.assert_builder_edit_rolled_back()

    def test_builder_edit_of_auto_merged_test_rolls_back_with_test_conflict_pending(self):
        other = "tests/test_other.py"
        self.put(self.src, other, self.common)
        self.start(RED_MSG, self.common + self.theirs)
        self.put(self.wt, other, self.common + self.ours)
        self.commit(self.wt, RED_MSG)
        self.advance_base(other, self.theirs + self.common)
        self.before = self.head()
        self.assert_builder_stopped(self.path, self.before)
        self.assertEqual(self.git(self.wt, "show", ":" + other),
                         (self.theirs + self.common + self.ours).strip())
        self.put(self.wt, other, self.common + self.ours)
        self.git(self.wt, "add", other)
        self.assertEqual(self.git(self.wt, "diff", "--name-only", "--diff-filter=U"), self.path)
        self.assert_builder_edit_rolled_back()

    def check_local_work_kept(self, handed_over):
        self.start(RED_MSG, self.common + self.theirs)
        self.put(self.wt, "b.txt", "local\n")
        self.put(self.wt, "notes.txt", "draft\n")
        status = self.git(self.wt, "status", "--porcelain", "-uall")
        diff = self.git(self.wt, "diff", "HEAD")
        self.assert_builder_stopped(self.path, self.before)
        if handed_over:
            self.as_writer()
            self.stage(self.common + self.ours + self.theirs)
            self.expect(0, "resolved")
            self.as_builder()
        self.git(self.wt, "add", "b.txt", "notes.txt")
        self.stage(self.common + self.ours)
        reason = self.expect(2, "refused")["reason"]
        self.assertRegex(reason, "tester|test_writer|寫測試")
        self.assertEqual(self.head(), self.before)
        self.assertFalse(self.merging(), reason)
        self.assertEqual(self.git(self.wt, "status", "--porcelain", "-uall"), status)
        self.assertEqual(self.git(self.wt, "diff", "HEAD"), diff)
        with open(os.path.join(self.wt, "notes.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "draft\n")

    def test_builder_resolution_of_test_conflict_keeps_staged_local_work(self):
        self.check_local_work_kept(handed_over=False)

    def test_builder_edit_after_writer_handoff_keeps_staged_local_work(self):
        self.check_local_work_kept(handed_over=True)

    def test_builder_staging_one_of_two_test_conflicts_rolls_back(self):
        self.start(RED_MSG, self.common + self.theirs)
        other = "tests/test_x.py"
        self.advance_base(other, "x = 2\n")
        self.assertCountEqual(self.expect(3, "red_conflict")["files"], [self.path, other])
        self.stage(self.common + self.ours + self.theirs)
        self.assertEqual(self.git(self.wt, "diff", "--name-only", "--diff-filter=U"), other)
        self.assert_builder_edit_rolled_back()

    def test_builder_resolution_in_manually_started_merge_rolls_back(self):
        self.advance_base("tests/test_x.py", "x = 2\n")
        self.before = self.head()
        with self.assertRaises(AssertionError):
            self.git(self.wt, "merge", "--no-ff", "--no-commit", "origin/agent")
        self.assertTrue(self.merging())
        self.assertEqual(self.git(self.wt, "diff", "--name-only", "--diff-filter=U"), "tests/test_x.py")
        self.put(self.wt, "tests/test_x.py", "x = 1\n")
        self.git(self.wt, "add", "tests/test_x.py")
        self.assert_builder_edit_rolled_back()

    def test_clean_replacement_needs_writer_confirmation_of_both_sides(self):
        self.common += "    assert 4 == 4\n"
        base = self.theirs + self.common.replace("1 == 1", "5 == 5")
        self.start(RED_MSG, base)
        self.assert_builder_stopped(self.path, self.before)
        both = base + self.ours
        self.assertEqual(self.git(self.wt, "show", ":" + self.path), both.strip())
        rc, _, text = self.main()
        self.assertNotEqual(rc, 0, text)
        self.assertTrue(self.merging())
        self.assertEqual(self.head(), self.before)
        self.as_writer()
        for incomplete in (base, both.replace(self.theirs, ""), both.replace("5 == 5", "1 == 1")):
            self.stage(incomplete)
            self.expect(2, "refused")
        self.stage(both)
        self.expect(0, "resolved")
        self.assertEqual(self.head(), self.before)
        self.as_builder()
        self.stage(base)
        self.expect(2, "refused")
        self.assertEqual(self.head(), self.before)
        self.restart_for_writer([self.path])
        self.stage(both)
        self.expect(0, "resolved")
        self.as_builder()
        self.expect(0, "merged")
        self.assertEqual(self.parents(), [self.before, self.target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), both.strip())

    def assert_not_committed(self):
        rc, _, text = self.main()
        self.assertNotEqual(rc, 0, text)
        self.assertEqual(self.head(), self.before)
        self.assertTrue(self.merging())

    def test_builder_cannot_finish_a_clean_replacement_without_the_writer(self):
        self.common += "    assert 4 == 4\n"
        base = self.common.replace("1 == 1", "5 == 5")
        self.start(RED_MSG, base)
        self.git(self.wt, "merge", "--no-ff", "--no-commit", "origin/agent")
        self.assert_not_committed()
        self.git(self.wt, "merge", "--abort")
        for content in (self.common + self.ours, base):
            with self.subTest(content=content):
                self.assert_builder_stopped(self.path, self.before)
                self.stage(content)
                self.expect(2, "refused")
                self.assertEqual(self.head(), self.before)
                if self.merging():
                    self.git(self.wt, "merge", "--abort")
        self.assert_builder_stopped(self.path, self.before)
        self.stage(base + self.ours)
        self.assert_not_committed()
        self.git(self.wt, "merge", "--abort")
        self.git(self.wt, "merge", "--no-ff", "--no-commit", "origin/agent")
        self.assert_not_committed()

    def test_untouched_clean_replacement_is_still_handed_to_the_writer_on_rerun(self):
        self.common += "    assert 4 == 4\n"
        self.start(RED_MSG, self.common.replace("1 == 1", "5 == 5"))
        self.assert_builder_stopped(self.path, self.before)
        self.assert_builder_stopped(self.path, self.before)

    def test_untouched_clean_replacement_and_text_conflict_are_still_handed_over_on_rerun(self):
        other = "tests/test_other.py"
        common = "def test_other():\n    assert 6 == 6\n    assert 7 == 7\n"
        self.put(self.src, other, common)
        self.start(RED_MSG, self.common + self.theirs)
        self.put(self.wt, other, common + "\ndef test_other_feature():\n    assert 8 == 8\n")
        self.commit(self.wt, RED_MSG)
        self.advance_base(other, common.replace("6 == 6", "9 == 9"))
        self.before = self.head()
        for attempt in ("first", "rerun"):
            with self.subTest(attempt=attempt):
                self.assertEqual(self.expect(3, "red_conflict")["files"], [other, self.path])
                self.assertTrue(self.merging())
                self.assertEqual(self.head(), self.before)

    def restart_for_writer(self, files):
        if self.merging():
            self.git(self.wt, "merge", "--abort")
        self.assertEqual(self.expect(3, "red_conflict")["files"], files)
        self.as_writer()

    def test_clean_replacement_and_text_conflict_are_confirmed_together(self):
        other = "tests/test_other.py"
        common = "def test_other():\n    assert 6 == 6\n    assert 7 == 7\n"
        feature = "\ndef test_other_feature():\n    assert 8 == 8\n"
        updated = common.replace("6 == 6", "9 == 9")
        self.put(self.src, other, common)
        self.start(RED_MSG, self.common + self.theirs)
        self.put(self.wt, other, common + feature)
        self.commit(self.wt, RED_MSG)
        self.advance_base(other, updated)
        self.before = self.head()
        self.target = self.git(self.wt, "rev-parse", "origin/agent")
        self.assertEqual(self.expect(3, "red_conflict")["files"], [other, self.path])
        both = self.common + self.ours + self.theirs
        self.stage(both)
        self.expect(2, "refused")
        self.assertEqual(self.head(), self.before)
        self.restart_for_writer([other, self.path])
        self.stage(both)
        self.put(self.wt, other, updated)
        self.git(self.wt, "add", other)
        self.expect(2, "refused")
        self.put(self.wt, other, updated + feature)
        self.git(self.wt, "add", other)
        self.expect(0, "resolved")
        self.as_builder()
        self.expect(0, "merged")
        self.assertEqual(self.parents(), [self.before, self.target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), both.strip())
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + other), (updated + feature).strip())

    def check_flow(self, message):
        self.start(message, self.common + self.theirs)
        self.assertEqual(self.expect(3, "red_conflict")["files"], [self.path])
        both = self.common + self.ours + self.theirs
        self.stage(both)
        self.expect(2, "refused")
        self.assertEqual(self.head(), self.before)
        self.restart_for_writer([self.path])
        self.stage(both)
        self.expect(0, "resolved")
        self.as_builder()
        self.stage(both + "\ndef test_extra():\n    assert True\n")
        self.expect(2, "refused")
        self.assertEqual(self.head(), self.before)
        self.restart_for_writer([self.path])
        self.stage(both)
        self.expect(0, "resolved")
        self.as_builder()
        self.expect(0, "merged")
        self.assertEqual(self.parents(), [self.before, self.target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), both.strip())

    def test_premise_conflict_is_resolved_by_the_writer_and_finished_by_the_builder(self):
        self.check_flow("test(x): premise — 調整前提（#582）\n\n原因：更新資料")

    def test_existing_test_conflict_is_resolved_by_the_writer_and_finished_by_the_builder(self):
        self.check_flow("chore: 同步資料（#582）")

    def check_replacement(self, feature, base, resolved):
        self.start("test(x): premise — 調整前提（#582）\n\n原因：更新資料", base, feature)
        self.assertEqual(self.expect(3, "red_conflict")["files"], [self.path])
        self.as_writer()
        self.stage(resolved)
        self.expect(0, "resolved")
        self.as_builder()
        self.expect(0, "merged")
        self.assertEqual(self.parents(), [self.before, self.target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), resolved.strip())

    def test_writer_selects_one_of_two_replacements_of_the_same_assertion(self):
        self.common = "def test_common():\n    assert len('abc') == 2\n"
        feature = self.common.replace("== 2", "== 3")
        base = self.common.replace("== 2", ">= 2")
        self.check_replacement(feature, base, feature)

    def test_writer_keeps_clean_premise_replacement_while_resolving_additions(self):
        self.common += "\n" * 6 + "def test_anchor():\n    assert True\n"
        updated = self.common.replace("1 == 1", "2 == 2")
        self.check_replacement(updated + self.ours, self.common + self.theirs,
                               updated + self.ours + self.theirs)

    def check_choice(self, feature, base, lossy, resolved):
        self.start("test(x): premise — 調整前提（#582）\n\n原因：更新資料", base, feature)
        self.assertEqual(self.expect(3, "red_conflict")["files"], [self.path])
        self.as_writer()
        for name, content in lossy.items():
            with self.subTest(lost=name):
                self.stage(content)
                self.expect(2, "refused")
        self.stage(resolved)
        self.expect(0, "resolved")
        self.as_builder()
        self.expect(0, "merged")
        self.assertEqual(self.parents(), [self.before, self.target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), resolved.strip())

    def test_writer_keeps_a_premise_deletion_without_losing_independent_tests(self):
        kept = "\n" * 6 + "def test_anchor():\n    assert True\n"
        feature = "import sys\n" + kept
        self.common = "import sys\n\n" + self.common + kept
        self.check_choice(feature + self.ours, self.common + self.theirs, {
            "base addition": feature + self.ours,
            "feature addition": feature + self.theirs,
            "untouched test": "import sys\n" + self.ours + self.theirs,
        }, feature + self.ours + self.theirs)

    def test_writer_selects_the_base_replacement_of_the_same_assertion(self):
        self.common = "def test_common():\n    assert len('abc') == 2\n"
        base = self.common.replace("== 2", ">= 2")
        self.check_replacement(self.common.replace("== 2", "== 3"), base, base)

    def test_writer_keeps_clean_base_replacement_without_losing_independent_tests(self):
        self.common += "\n" * 6 + "def test_anchor():\n    assert True\n"
        updated = self.common.replace("1 == 1", "2 == 2")
        self.check_choice(self.common + self.ours, updated + self.theirs, {
            "base addition": updated + self.ours,
            "feature addition": updated + self.theirs,
            "base replacement": self.common + self.ours + self.theirs,
        }, updated + self.ours + self.theirs)

    def command_lists(self):
        self.common = ("class Commands(unittest.TestCase):\n"
                       "    def test_commands(self):\n"
                       "        self.assertTrue(actual)\n"
                       "        self.assertEqual(actual, ['init'])\n")
        feature = self.common.replace("]", ", 'commit-lint-since']")
        base = self.common.replace("]", ", 'status-line']")
        return feature, base, feature.replace("]", ", 'status-line']")

    def test_writer_combines_list_additions_without_losing_checks(self):
        feature, base, both = self.command_lists()
        self.check_choice(feature, base, {
            "message": base.replace("])", "], msg='commit-lint-since')"),
            "method": both.replace("assertEqual", "assertIn"),
            "original": both.replace("'init', ", ""),
            "independent": both.replace("        self.assertTrue(actual)\n", ""),
        }, both)

    def test_writer_combines_additions_after_uncontested_deletion(self):
        self.common = "def test_commands(self):\n    self.assertEqual(actual, ['init', 'old'])\n"
        feature = self.common.replace("'old'", "'feature'")
        base = self.common.replace("]", ", 'base']")
        self.check_replacement(feature, base, feature.replace("]", ", 'base']"))

    def reject_partial_list(self, content):
        feature, base, _ = self.command_lists()
        self.start(RED_MSG, base, feature)
        self.expect(3, "red_conflict")
        self.as_writer()
        self.stage(content)
        self.expect(2, "refused")

    def test_writer_cannot_drop_feature_item(self):
        _, base, _ = self.command_lists()
        self.reject_partial_list(base)

    def test_writer_cannot_drop_base_item(self):
        feature, _, _ = self.command_lists()
        self.reject_partial_list(feature)

    def test_writer_cannot_supply_missing_item_in_comment(self):
        feature, _, _ = self.command_lists()
        self.reject_partial_list(feature.rstrip() + "  # status-line\n")

    def test_writer_refusal_identifies_uncomparable_assertion(self):
        self.common = ("def test_total(self):\n"
                       "    self.assertTrue(actual)\n"
                       "    self.assertEqual(actual, count)\n")
        feature = self.common.replace("count", "count + left")
        base = self.common.replace("count", "count + right")
        self.start(RED_MSG, base, feature)
        self.expect(3, "red_conflict")
        self.as_writer()
        self.stage(self.common.replace("count", "count + left + right"))
        reason = self.expect(2, "refused")["reason"]
        self.assertIn("test_total", reason)
        self.assertRegex(reason, r"(?<!\d)3(?!\d)")

    def test_writer_combines_each_list_separately(self):
        def content(names, steps):
            return ("def test_lists(self):\n"
                    f"    self.assertEqual(names, {names})\n"
                    f"    self.assertEqual(steps, {steps})\n")

        self.common = content("['init']", "['run']")
        feature = content("['init', 'left']", "['run', 'run']")
        base = content("['init', 'right']", "['run', 'stop']")
        both = content("['init', 'left', 'right']", "['run', 'run', 'stop']")
        self.check_choice(feature, base, {
            "other list": content("['init', 'left', 'stop']", "['run', 'run', 'right']"),
            "positional message": content("['init', 'left'], 'right'", "['run', 'run', 'stop']"),
            "repeated item": content("['init', 'left', 'right']", "['run', 'stop']"),
            "subject": both.replace("(names,", "(['init', 'left', 'right'],"),
        }, both)

    def test_writer_refusal_identifies_list_missing_an_item(self):
        feature, base, both = self.command_lists()
        self.start(RED_MSG, base, feature)
        self.expect(3, "red_conflict")
        self.as_writer()
        for name, content in {"original item": both.replace("'init', ", ""), "base item": feature}.items():
            with self.subTest(missing=name):
                self.stage(content)
                reason = self.expect(2, "refused")["reason"]
                self.assertIn("test_commands", reason)
                self.assertRegex(reason, r"(?<!\d)4(?!\d)")

    def test_clean_base_edit_of_a_premise_test_still_merges(self):
        self.common = "import sys\n" + "\n" * 6 + self.common
        base = self.common.replace("import sys", "import os")
        self.start("test(x): premise — 調整前提（#582）\n\n原因：更新資料", base)
        self.expect(0, "merged")
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), (base + self.ours).strip())


if __name__ == "__main__":
    unittest.main()
