import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import _paths
import lead_run
from test_lead_run import GOOD_BUILD, FakeDrive, finding, make, ok
from test_red_by_tester_chain import CHAIN, DECISION, WROTE, RecordsIO, chain_drive, names, val

RUNNING = (5, {"status": "running", "agent_status": "working"})
WRONG = ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none", blockers=["題目清單已變更"]))
DENIED = ok(dict(WRONG[1]["result"], needs_decision="permission"))
OLD_TEST = ("import unittest\nfrom impl import questions\n\n\n"
            "class Questions(unittest.TestCase):\n"
            "    def test_list(self): self.assertEqual(questions, [1])\n")
MARKER = "builder_only_7f3a"


class StashFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.io = RecordsIO()
        self.root = None
        self.changed = False
        self.rewritten = False
        self.states = []
        self.seen = []

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True)

    def runner(self, drive):
        self.drive = drive
        runner, _, _ = make(self.tmp, drive=self.dispatch, resolved=CHAIN, io=self.io)
        if self.root is None:
            self.build_repo(Path(runner.wt_path))
        return runner

    def build_repo(self, root):
        self.root = root
        root.mkdir(parents=True)
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")
        (root / "impl.py").write_text("questions = [1]\n")
        (root / "test_x.py").write_text(OLD_TEST)
        self.git("add", ".")
        self.git("commit", "-qm", "base")

    def dispatch(self, argv):
        name = val(argv, "--name")
        if "builder" in name:
            if not self.changed:
                self.changed = True
                self.change()
            else:
                self.seen.append(self.snapshot_tree())
        elif "test-writer" in name and self.changed:
            self.states.append(self.git("status", "--porcelain"))
            if not self.rewritten:
                self.rewritten = True
                self.rewrite()
        return self.drive(argv)

    def change(self):
        (self.root / "impl.py").write_text("questions = [1, 2]\n")
        (self.root / "new.py").write_text(f"{MARKER} = True\n")

    def rewrite(self):
        base = self.git("show", "HEAD:test_x.py")
        (self.root / "test_x.py").write_text(base.replace("[1]", "[1, 2]"))
        self.git("commit", "-qm", "red", "--", "test_x.py")

    def conflicting_rewrite(self):
        StashFixture.rewrite(self)
        (self.root / "impl.py").write_text("questions = [1, 3]\n")
        self.git("commit", "-qam", "concurrent change")

    def snapshot_tree(self):
        files = ("impl.py", "new.py", "test_x.py")
        return {f: (self.root / f).read_text() if (self.root / f).exists() else None for f in files}

    def assert_restored(self, tree):
        self.assertEqual(tree["impl.py"], "questions = [1, 2]\n")
        self.assertEqual(tree["new.py"], f"{MARKER} = True\n")
        self.assertIn("[1, 2]", tree["test_x.py"])

    def interrupt(self, runner):
        with self.assertRaises(lead_run.Waiting):
            runner.verify(7)


class MergeInProgressTest(StashFixture):
    def change(self):
        self.git("checkout", "-qb", "incoming")
        (self.root / "impl.py").write_text("questions = [1, 2]\n")
        self.git("commit", "-qam", "incoming")
        self.git("checkout", "-q", "-")
        self.git("merge", "--no-ff", "--no-commit", "incoming")
        (self.root / "impl.py").write_text("questions = [1, 2, 3]\n")
        self.before = self.merge_state()

    def merge_state(self):
        return (self.git("rev-parse", "MERGE_HEAD"), self.git("ls-files", "--stage"),
                self.git("status", "--porcelain"), self.snapshot_tree())

    def rewrite(self):
        self.writer_state = self.merge_state()

    def test_pending_merge_blocks_writers_and_preserves_index_and_worktree(self):
        result = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.states, [], result)
        self.assertEqual(self.seen, [], result)
        self.assertTrue(result.get("blocker"), result)
        self.assertEqual(self.merge_state(), self.before)


class LinkedWorktreeMergeTest(MergeInProgressTest):
    def build_repo(self, root):
        super().build_repo(Path(self.tmp) / "main-repo")
        self.git("worktree", "add", "-q", "-b", "linked", str(root))
        self.root = root

    def merge_without_changes(self):
        self.git("checkout", "-qb", "incoming")
        self.git("commit", "-q", "--allow-empty", "-m", "incoming")
        self.git("checkout", "-q", "-")
        self.git("merge", "-q", "--no-ff", "--no-commit", "-s", "ours", "incoming")
        self.before = self.merge_state()

    def test_clean_pending_merge_in_linked_worktree_blocks_writers(self):
        self.change = self.merge_without_changes
        result = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.before[2], "")
        self.assertEqual(self.states, [], result)
        self.assertEqual(self.seen, [], result)
        self.assertTrue(result.get("blocker"), result)
        self.assertEqual(self.merge_state(), self.before)


class PendingWriterTest(StashFixture):
    def check_pending(self, mode, backup=False):
        if not backup:
            self.change = lambda: None
        path = "test_new.py" if mode == "??" else "test_x.py"
        text = OLD_TEST.replace("[1]", "[1, 2]")

        def edit():
            (self.root / path).write_text(text)
            if mode == "M ":
                self.git("add", path)

        self.rewrite = edit
        drive = FakeDrive()
        drive.on("test-writer-r3", RUNNING)
        drive.on("test-writer", ok(WROTE))
        drive.on("builder", WRONG)
        self.interrupt(self.runner(drive))
        self.assertEqual(self.states, [""])
        expected = f"{mode} {path}\n"
        self.assertEqual(self.git("status", "--porcelain"), expected)
        finish = chain_drive(builder=[ok(GOOD_BUILD)])

        def resume(argv):
            if "test-writer-r3" in val(argv, "--name"):
                self.assertEqual(self.states[-1], expected)
                self.assertEqual((self.root / path).read_text(), text)
                self.git("add", path)
                self.git("commit", "-qm", "red")
            return finish(argv)

        result = self.runner(resume).verify(7)
        self.assertEqual(self.states, ["", expected, ""], result)
        self.assertEqual(len(self.seen), 1, result)
        if backup:
            self.assert_restored(self.seen[0])

    def test_unstaged_writer_edit_survives_restart(self):
        self.check_pending(" M")

    def test_staged_writer_edit_survives_restart(self):
        self.check_pending("M ")

    def test_untracked_writer_file_survives_restart(self):
        self.check_pending("??")

    def test_pending_edit_survives_restart_with_builder_backup(self):
        self.check_pending(" M", backup=True)


class RerunStashTest(StashFixture):
    def test_rerun_after_an_interrupted_writer_keeps_the_implementation_aside_then_restores_it(self):
        drive = FakeDrive()
        drive.on("test-writer-r4", RUNNING, ok(WROTE))
        drive.on("test-writer", ok(WROTE))
        drive.on("builder", WRONG)
        self.interrupt(self.runner(drive))
        result = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.states, [""] * 4, result)
        self.assertEqual(len(self.seen), 1, result)
        self.assert_restored(self.seen[0])
        self.assertEqual(result["review"], "pass", result)

    def test_rerun_while_the_resumed_builder_runs_does_not_restore_twice(self):
        self.interrupt(self.runner(chain_drive(builder=[WRONG, RUNNING])))
        result = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.states, ["", ""], result)
        self.assertEqual(len(self.seen), 2, result)
        for tree in self.seen:
            self.assert_restored(tree)
        self.assertEqual(result["review"], "pass", result)

class ReopenedWriterStashTest(StashFixture):
    def test_writers_reopened_by_a_decision_also_see_head_and_the_builder_gets_it_back(self):
        first = self.runner(chain_drive(builder=[WRONG, DENIED])).verify(7)
        self.assertEqual(first["reason"], "coordinator_decision", first)
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        result = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(names(self.drive)[:2], ["i7-codex-test-writer-r5", "i7-claude-test-writer-r6"])
        self.assertEqual(self.states, [""] * 4, result)
        self.assert_restored(self.seen[-1])
        self.assertEqual(result["review"], "pass", result)
class SameFileStashTest(StashFixture):
    def build_repo(self, root):
        super().build_repo(root)
        (root / "extra.py").write_text("questions = [1]\n" + "\n" * 8 + "enabled = True\n")
        self.git("add", "extra.py")
        self.git("commit", "-qm", "extra")

    def change(self):
        super().change()
        path = self.root / "extra.py"
        path.write_text(path.read_text().replace("True", "bool(questions)"))

    def rewrite(self):
        super().rewrite()
        path = self.root / "extra.py"
        path.write_text(path.read_text().replace("[1]", "[1, 2]"))
        self.git("commit", "-qam", "concurrent change")

    def test_edits_to_different_lines_of_a_product_file_both_survive_the_restore(self):
        result = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.states, ["", ""], result)
        self.assertEqual(len(self.seen), 1, result)
        self.assert_restored(self.seen[0])
        extra = (self.root / "extra.py").read_text()
        self.assertIn("enabled = bool(questions)", extra)
        self.assertIn("[1, 2]", extra)
        self.assertEqual(result["review"], "pass", result)

class ConflictKeepsWorkTest(StashFixture):
    rewrite = StashFixture.conflicting_rewrite

    def change(self):
        super().change()
        (self.root / "extra.py").write_text("values = [1, 3]\n")

    def test_new_decision_resumes_after_manual_restore_without_reapplying(self):
        first = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)
        self.assertTrue(first.get("blocker"), first)
        self.assertEqual(self.seen, [])
        super().change()
        resolved = self.snapshot_tree()
        self.assert_restored(resolved)
        again = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertTrue(again.get("blocker"), again)
        self.assertEqual(self.seen, [])
        decision = DECISION.replace("寫測試的 tester 補經 verify CLI 的正向案例",
                                    "已人工還原實作並解決衝突，繼續派 builder")
        self.io.records.append({"author": "lead-acct", "body": decision})
        result = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.seen, [resolved], result)
        self.assertEqual(result["review"], "pass", result)

    def test_only_a_decision_newer_than_the_hold_resumes_after_manual_restore(self):
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        first = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)
        self.assertTrue(first.get("blocker"), first)
        super().change()
        resolved = self.snapshot_tree()
        self.assert_restored(resolved)
        again = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertTrue(again.get("blocker"), again)
        self.assertEqual(self.seen, [], again)
        newer = ("coordinator 決定（2026-12-09）\n\n決定：已人工還原實作並解決衝突，繼續派 builder\n\n"
                 "[decision:coordinator-1c86262fad]\n")
        self.io.records.append({"author": "lead-acct", "body": newer})
        result = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.seen, [resolved], result)
        self.assertEqual(result["review"], "pass", result)

    def saved_in_box(self, text):
        box = Path(self.tmp) / "box"
        return any(text.encode() in p.read_bytes() for p in box.rglob("*") if p.is_file())

    def test_a_restore_conflict_leaves_the_implementation_saved_in_box_and_a_rerun_stays_blocked(self):
        first = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.seen, [], first)
        self.assertTrue(first.get("blocker"), first)
        for text in (f"{MARKER} = True", "questions = [1, 2]", "[1, 3]"):
            self.assertTrue(self.saved_in_box(text), text)
        again = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assertEqual(self.seen, [], again)
        self.assertTrue(again.get("blocker"), again)
        self.assertTrue(self.saved_in_box(f"{MARKER} = True"))


class LayeredStashTest(StashFixture):
    def change(self):
        path = self.root / "impl.py"
        path.write_text("questions = [1, 3]\n")
        self.git("add", "impl.py")
        path.write_text("questions = [1, 2]\n")
        self.assertEqual(self.git("status", "--porcelain"), "MM impl.py\n")

    def snapshot_tree(self):
        return super().snapshot_tree() | {"index": self.git("show", ":impl.py")}

    def assert_layers(self, result):
        self.assertEqual(self.states, ["", ""], result)
        self.assertEqual(len(self.seen), 1, result)
        self.assertEqual(self.seen[0]["index"], "questions = [1, 3]\n")
        self.assertEqual(self.seen[0]["impl.py"], "questions = [1, 2]\n")
        self.assertIn("[1, 2]", self.seen[0]["test_x.py"])

    def test_same_file_layers_survive_writer_round(self):
        result = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)
        self.assert_layers(result)

    def test_saving_requires_new_decision_and_clean_tree(self):
        original = subprocess.check_output

        def interrupt_apply(args, **kwargs):
            if args[:2] == ["git", "apply"] and "-R" in args:
                raise subprocess.CalledProcessError(1, args)
            return original(args, **kwargs)

        self.io.records.append({"author": "lead-acct", "body": DECISION})
        with mock.patch.object(subprocess, "check_output", interrupt_apply):
            first = self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)
        self.assertTrue(first.get("blocker"), first)
        self.git("restore", "--source=HEAD", "--staged", "--worktree", "impl.py")
        again = self.runner(chain_drive()).verify(7)
        self.assertTrue(again.get("blocker"), again)
        self.assertEqual(self.states, [])
        newer = ("coordinator 決定（2026-12-09）\n\n決定：已核對存檔，繼續派測試\n\n"
                 "[decision:coordinator-1c86262fad]\n")
        self.io.records.append({"author": "lead-acct", "body": newer})
        self.change()
        dirty = self.runner(chain_drive()).verify(7)
        self.assertTrue(dirty.get("blocker"), dirty)
        self.assertEqual(self.states, [])
        self.assertEqual(self.seen, [])
        self.git("restore", "--source=HEAD", "--staged", "--worktree", "impl.py")
        result = self.runner(chain_drive(builder=[ok(GOOD_BUILD)])).verify(7)
        self.assert_layers(result)


class CapReturnTest(StashFixture):
    def after_return(self, drive=None):
        from test_cap_decision import CapScenario

        scenario = CapScenario()
        scenario.reach_cap()
        self.tmp, self.io = scenario.tmp, scenario.io
        runner = self.runner(drive or chain_drive(builder=[ok(GOOD_BUILD)]))
        runner.bind(self.io)
        self.assertEqual(runner.resume_state(7)["stage"], "verify")
        self.changed = True
        self.change()
        return runner.verify(7)

    def resume_runner(self, drive):
        runner = self.runner(drive)
        runner.bind(self.io)
        self.assertEqual(runner.resume_state(7)["stage"], "verify")
        return runner

    def test_return_after_manual_restore_resumes_interrupted_builder_with_both_layers(self):
        import decisions

        self.rewrite = self.conflicting_rewrite
        first = self.after_return()
        self.assertIn("還原失敗", first["blocker"])
        self.assertEqual(self.seen, [])
        super().change()
        self.git("add", "impl.py")
        decision = "已人工還原並解決衝突，退回繼續修正"
        self.io.comment(7, decisions.coordinator_comment("return", "#682", decision, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, decision))
        self.interrupt(self.resume_runner(chain_drive(builder=[RUNNING])))
        self.assert_restored(self.seen[0])
        (self.root / "impl.py").write_text("questions = [1, 2, 3]\n")
        self.assertEqual(self.git("show", ":impl.py"), "questions = [1, 2]\n")
        before = self.snapshot_tree()
        index = self.git("ls-files", "--stage")
        retry = chain_drive(builder=[ok(GOOD_BUILD)])
        indexes = []

        def dispatch(argv):
            if "builder" in val(argv, "--name"):
                indexes.append(self.git("ls-files", "--stage"))
            return retry(argv)

        result = self.resume_runner(dispatch).verify(7)
        self.assertEqual(self.seen[1:], [before], result)
        self.assertEqual(indexes, [index], result)
        self.assertEqual(self.git("ls-files", "--stage"), index)
        self.assertEqual([name for name in names(retry) if "test-writer" in name], [], result)

    def test_second_return_resumes_builder_during_merge_without_saving_again(self):
        import decisions

        blocked = FakeDrive()
        blocked.on("test-writer", ok(dict(WROTE, status="blocked_real", red_commits=[], blockers=["無法補測"])))
        self.rewrite = lambda: None
        self.assertIn("無法補測", self.after_return(blocked)["blocker"])
        decision = "再次退回補測"
        self.io.comment(7, decisions.coordinator_comment("return", "#682", decision, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, decision))
        drive = chain_drive(builder=[RUNNING, ok(GOOD_BUILD)])
        self.interrupt(self.resume_runner(drive))
        self.assertEqual(self.seen[0]["impl.py"], "questions = [1, 2]\n")
        incoming = self.git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "base").strip()
        self.git("merge", "--no-ff", "--no-commit", incoming)
        (self.root / "impl.py").write_text("questions = [1, 2, 3]\n")
        before = self.snapshot_tree()
        result = self.resume_runner(drive).verify(7)
        self.assertEqual(self.seen[1:], [before], result)
        self.assertEqual(self.git("rev-parse", "MERGE_HEAD").strip(), incoming)

    def test_second_return_resumes_builder_without_dispatching_writers_again(self):
        import decisions

        blocked = FakeDrive()
        blocked.on("test-writer", ok(dict(WROTE, status="blocked_real", red_commits=[], blockers=["無法補測"])))
        self.rewrite = lambda: None
        self.assertIn("無法補測", self.after_return(blocked)["blocker"])
        decision = "再次退回補測"
        self.io.comment(7, decisions.coordinator_comment("return", "#682", decision, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, decision))
        self.interrupt(self.resume_runner(chain_drive(builder=[RUNNING])))
        self.assertEqual(self.seen[0]["impl.py"], "questions = [1, 2]\n")
        (self.root / "impl.py").write_text("questions = [1, 2, 3]\n")
        before = self.snapshot_tree()
        retry = chain_drive(builder=[ok(GOOD_BUILD)])
        result = self.resume_runner(retry).verify(7)
        self.assertEqual([name for name in names(retry) if "test-writer" in name], [], result)
        self.assertEqual(self.seen[1:], [before], result)

    def test_gate_fix_restore_conflict_blocks_rerun_before_gates(self):
        from test_lead_run import GOOD_BODY

        drive = chain_drive(builder=[ok(GOOD_BUILD), WRONG])

        def dispatch(argv):
            if "builder" in val(argv, "--name"):
                self.io.head = "c" * 40
                self.io.snap = dict(self.io.snap, body=GOOD_BODY.replace("Closes #7", ""))
                if len(self.seen) == 2:
                    (self.root / "impl.py").write_text("questions = [1, 4]\n")
            return drive(argv)

        self.rewrite = lambda: None
        gate = self.after_return(dispatch)
        self.assertFalse(gate["gates_ok"], gate)
        self.assertIn("closes_exactly_one", gate["feedback"])
        self.rewritten = False
        self.rewrite = self.conflicting_rewrite
        self.io.fix(7, gate["feedback"])
        self.assertEqual(len(self.seen), 2)
        self.assertIn("[1, 2]", self.git("show", "HEAD:test_x.py"))
        self.io.snap = dict(self.io.snap, body=GOOD_BODY)
        retry = chain_drive()
        self.io.calls.clear()
        result = self.resume_runner(retry).verify(7)
        self.assertNotIn(("snapshot", 12), self.io.calls, result)
        self.assertEqual(names(retry), [], result)
        self.assertTrue(result.get("blocker"), result)

    def check_approve(self, interrupt):
        import decisions
        from test_stale_verdict import SPEC_FAIL2

        blocked = FakeDrive()
        blocked.on("test-writer", ok(dict(WROTE, status="blocked_real", red_commits=[], blockers=["無法補測"])))
        self.rewrite = lambda: None
        report = self.after_return(blocked)
        self.assertIn("無法補測", report["blocker"])
        self.assertEqual(self.states, [""])
        decision = "同意繼續審查"
        self.io.comment(7, decisions.coordinator_comment("approve", "#682", decision, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, decision))
        steps = [WRONG, ok(GOOD_BUILD)]
        drive = chain_drive(builder=[RUNNING, *steps] if interrupt else steps)
        drive.on("review-spec", ok(SPEC_FAIL2))

        def dispatch(argv):
            if "builder" in val(argv, "--name") and len(self.seen) == (2 if interrupt else 1):
                (self.root / "impl.py").write_text("questions = [1, 2, 3]\n")
            return drive(argv)

        def resume():
            runner = self.runner(dispatch)
            runner.bind(self.io)
            self.assertEqual(runner.resume_state(7)["stage"], "verify")
            return runner

        runner = resume()
        review = runner.verify(7)
        self.assertEqual(review.get("review"), "return", review)
        if interrupt:
            with self.assertRaises(lead_run.Waiting):
                runner.fix(7, review["feedback"])
            resume().verify(7)
        else:
            runner.fix(7, review["feedback"])
        attempts = 2 if interrupt else 1
        restored = [tree["impl.py"] for tree in self.seen[:attempts]]
        self.assertEqual((restored, self.states), (["questions = [1, 2]\n"] * attempts, ["", "", ""]))
        self.assertEqual(len(self.seen), attempts + 1)
        for tree in self.seen[:attempts]:
            self.assertEqual(tree["new.py"], f"{MARKER} = True\n")
        self.assertEqual(self.seen[-1]["impl.py"], "questions = [1, 2, 3]\n")
        self.assertEqual(self.seen[-1]["new.py"], f"{MARKER} = True\n")

    def test_approve_after_blocked_writer_restores_before_fix(self):
        self.check_approve(False)

    def test_approve_after_blocked_writer_restores_on_fix_resume(self):
        self.check_approve(True)

    def test_cap_return_isolates_uncommitted_implementation(self):
        result = self.after_return()
        self.assertEqual(self.states, ["", ""], result)
        self.assertEqual(len(self.seen), 1, result)
        self.assert_restored(self.seen[0])

    def test_cap_return_blocks_pending_merge_even_when_clean(self):
        self.merge_state = lambda: MergeInProgressTest.merge_state(self)
        self.change = lambda: LinkedWorktreeMergeTest.merge_without_changes(self)
        self.rewrite = lambda: None
        result = self.after_return()
        self.assertEqual(self.before[2], "")
        self.assertEqual(self.states, [], result)
        self.assertEqual(self.seen, [], result)
        self.assertTrue(result.get("blocker"), result)
        self.assertEqual(self.merge_state(), self.before)


class FirstWriterRoundTest(StashFixture):
    def first_round(self):
        runner = self.runner(chain_drive(builder=[ok(GOOD_BUILD)]))
        self.changed = True
        self.change()
        return runner.verify(7)

    def test_first_round_isolates_uncommitted_implementation(self):
        result = self.first_round()
        self.assertEqual(self.states, ["", ""], result)
        self.assertEqual(len(self.seen), 1, result)
        self.assert_restored(self.seen[0])

    def test_first_round_blocks_pending_merge_even_when_clean(self):
        self.merge_state = lambda: MergeInProgressTest.merge_state(self)
        self.change = lambda: LinkedWorktreeMergeTest.merge_without_changes(self)
        self.rewrite = lambda: None
        result = self.first_round()
        self.assertEqual(self.before[2], "")
        self.assertEqual(self.states, [], result)
        self.assertEqual(self.seen, [], result)
        self.assertTrue(result.get("blocker"), result)
        self.assertEqual(self.merge_state(), self.before)


if __name__ == "__main__":
    unittest.main()
