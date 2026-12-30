import json
import subprocess
from pathlib import Path
import unittest

import _paths
import lead_run
import test_merge_proof_snapshot as history
from test_lead_run import FakeIO, GOOD_BODY, GOOD_BUILD, make, ok
from test_lead_resume import OPEN, ResumeIOForRunner, _block, _comment
from test_red_by_tester_chain import CHAIN, DECISION, WROTE, chain_drive, names, val


class LeadMergeProofTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.h = history.MergeProofSnapshotTest()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.paths = [history.PATH, history.OTHER]
        self.drive = chain_drive()
        self.drive.on("test-writer", ok(dict(WROTE, red_commits=[])))
        self.merged = None

    def snapshot(self, pr):
        snap = lead_run.fetch_snapshot(self.h, "o/r", pr, str(self.h.repo))
        return dict(snap, body=self.pr_body)

    pr_body = GOOD_BODY
    records = ()

    def runner(self, io=None):
        io = io or FakeIO()
        io.pr_snapshot = self.snapshot
        runner, _, _ = make(self.tmp, drive=self.dispatch, resolved=CHAIN, io=io)
        wt = Path(runner.wt_path)
        wt.parent.mkdir(parents=True, exist_ok=True)
        if not wt.exists():
            wt.symlink_to(self.h.repo, target_is_directory=True)
        self.h.git("update-ref", "refs/remotes/origin/agent", "agent")
        return runner

    def dispatch(self, argv):
        reply = self.drive(argv)
        name = val(argv, "--name")
        task = self.drive.tasks[name][-1]
        if "test-writer" in name and self.merged:
            self.assertEqual(val(argv, "--gh-user"), "tw-acct")
            self.assertIn("premise", task)
            lines = [line.strip() for line in task.splitlines() if line.strip().startswith("Merge-Proof: ")]
            expected = [f"Merge-Proof: {self.merged} {self.h.blob(self.merged, p)} {p}" for p in self.paths]
            self.assertCountEqual(lines, expected)
            self.h.put("\n".join(lines), "tests/proof.txt")
            self.h.commit("tw-acct", "test(x): premise — 確認合併（#7）", "原因：核對雙方測試", "\n".join(lines))
        return reply

    def test_builder_merge_returns_to_same_writer_before_review(self):
        conflict = dict(GOOD_BUILD, status="red_conflict", blockers=self.paths)
        self.drive.on("builder", ok(conflict), ok(GOOD_BUILD))
        normal = self.dispatch

        def resolve(argv):
            reply = normal(argv)
            if len(self.drive.calls) == 1:
                self.h.start_merge()
            elif len(self.drive.calls) == 2:
                self.h.put("a = 5\n", *self.paths)
            elif len(self.drive.calls) == 3:
                self.merged = self.h.commit("bld-acct", "Merge branch 'agent' into feature")
            return reply

        self.dispatch = resolve
        runner = self.runner()
        runner.sync_base(7, "合併 origin/agent")
        result = runner.verify(7)
        order = names(self.drive)
        self.assertIn("test-writer", order[1])
        self.assertEqual(order[:4], ["i7-codex-builder", order[1], "i7-codex-builder", order[1]], result)
        self.h.check(("pass",))
        self.assertEqual(result.get("review"), "pass", result)

    def test_resume_routes_missing_proof_to_writer_without_counting_fix(self):
        self.merged = self.h.merge("a = 5\n")
        self.h.confirm((self.merged, self.h.blob(self.merged, history.PATH), history.PATH))
        self.paths = [history.OTHER]
        head = self.h.git("rev-parse", "HEAD")
        io = ResumeIOForRunner(dict(OPEN, headRefOid=head),
                               [_comment(dict(_block("builder", "fix"), head_sha=self.merged))])
        runner = self.runner(io)
        self.assertEqual(runner.resume_state(7)["stage"], "verify")
        result = runner.verify(7)
        if result.get("review") == "return":
            runner.fix(7, result["feedback"])
            result = runner.verify(7)
        self.assertIn("test-writer", names(self.drive)[0])
        self.assertEqual(runner.fix_rounds(), 0)
        self.assertEqual(result.get("review"), "pass", result)
        self.h.check(("pass",))
        self.assertEqual(sum("test-writer" in n for n in names(self.drive)), 1)

    def resumed(self):
        head = self.h.git("rev-parse", "HEAD")
        runner = self.runner(ResumeIOForRunner(dict(OPEN, headRefOid=head),
                                               [_comment(dict(_block("builder", "fix"), head_sha=head))]))
        self.assertEqual(runner.resume_state(7)["stage"], "verify")
        return runner

    def settle(self, runner):
        result = runner.verify(7)
        if result.get("review") == "return":
            runner.fix(7, result["feedback"])
            result = runner.verify(7)
        return result

    def writers(self):
        return [n for n in names(self.drive) if "test-writer" in n]

    def test_later_conflicting_merge_is_confirmed_again_by_the_writer(self):
        first = self.h.merge("a = 5\n")
        self.h.confirm(*[(first, self.h.blob(first, p), p) for p in self.paths])
        self.h.check(("pass",))
        self.h.advance_base("a = 6\n")
        self.merged = self.h.merge("a = 7\n")
        result = self.settle(self.resumed())
        self.assertIn("test-writer", names(self.drive)[0])
        self.assertEqual(len(self.writers()), 1, result)
        self.h.check(("pass",))
        self.assertEqual(result.get("review"), "pass", result)

    def test_builder_confirmation_still_sends_every_file_to_the_writer(self):
        self.merged = self.h.merge("a = 5\n")
        self.h.confirm(*[(self.merged, self.h.blob(self.merged, p), p) for p in self.paths], who="bld-acct")
        self.h.check(("fail",))
        result = self.settle(self.resumed())
        self.assertIn("test-writer", names(self.drive)[0])
        self.assertEqual(len(self.writers()), 1, result)
        self.h.check(("pass",))

    def merge_cleanly(self, path):
        self.h.git("checkout", "agent")
        self.h.put("b = 1\n", path)
        self.h.commit("base-acct", "base")
        self.h.git("checkout", "feature")
        self.h.git("-c", "user.name=bld-acct", "-c", "user.email=1001+bld-acct@users.noreply.github.com",
                   "merge", "--no-ff", "-m", "Merge branch 'agent' into feature", "agent")

    def test_merges_without_test_conflicts_add_no_writer_work(self):
        self.merged = self.h.merge("a = 5\n")
        self.merge_cleanly("tests/test_c.py")
        runner = self.resumed()
        result = self.settle(runner)
        self.assertIn("test-writer", names(self.drive)[0])
        self.assertEqual(result.get("review"), "pass", result)
        self.merge_cleanly("tests/test_d.py")
        result = runner.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(self.writers()), 1, result)

    def test_writer_restoring_lost_tests_hands_over_to_the_builder_before_confirming(self):
        self.merged = self.h.merge("a = 5\n")
        confirm, restored = self.dispatch, []

        def restore_first(argv):
            if "test-writer" in val(argv, "--name") and not restored:
                self.drive(argv)
                self.h.put("a = 8\n", "tests/test_restored.py")
                restored.append(self.h.commit("tw-acct", "test(x): red — 補回遺漏的測試（#7）"))
                return 0, json.dumps(ok(dict(WROTE, red_commits=restored))[1])
            reply = confirm(argv)
            if "builder" in val(argv, "--name") and len(restored) == 1:
                self.h.put("a = 8\n", "src/a.py")
                restored.append(self.h.commit("bld-acct", "fix(x): 補回行為（#7）", f"Red: {restored[0]}"))
            return reply

        self.dispatch = restore_first
        result = self.settle(self.resumed())
        order = names(self.drive)
        self.assertIn("test-writer", order[0])
        self.assertEqual(order[1], "i7-codex-builder", result)
        self.assertIn("test-writer", "".join(order[2:]), result)
        self.assertNotIn("blocker", result)
        self.h.check(("pass",))

    def cache_results(self):
        dispatch, done = self.dispatch, {}

        def cached(argv):
            name = val(argv, "--name")
            key = (Path(val(argv, "--task-file")).read_text(),
                   json.loads(Path(val(argv, "--schema-file")).read_text()))
            if name in done and done[name][0] == key:
                return 0, json.dumps(dict(done[name][1], cached=True))
            code, raw = dispatch(argv)
            if code == 0:
                done[name] = key, json.loads(raw)
            return code, raw

        self.dispatch = cached

    def interrupt_after_resolution(self):
        self.h.start_merge()
        self.resolve = True
        conflict = dict(GOOD_BUILD, status="red_conflict", blockers=self.paths)
        self.drive.on("builder", ok(conflict), ok(GOOD_BUILD))
        dispatch = self.dispatch

        def work(argv):
            reply = dispatch(argv)
            if "test-writer" in val(argv, "--name"):
                if self.resolve:
                    self.h.put("a = 5\n", *self.paths)
            elif json.loads(reply[1])["result"]["status"] == "done":
                if not self.h.git("ls-files", "-u"):
                    self.h.commit("bld-acct", "Merge branch 'agent' into feature")
            return reply

        self.dispatch = work
        self.cache_results()
        cached = self.dispatch

        def interrupt(argv):
            reply = cached(argv)
            if "test-writer" in val(argv, "--name"):
                raise lead_run.Waiting("中斷")
            return reply

        self.dispatch = interrupt
        with self.assertRaises(lead_run.Waiting):
            self.runner().sync_base(7, "合併 origin/agent")
        self.dispatch = cached
        self.assertEqual(self.h.git("ls-files", "-u"), "")
        self.assertEqual(len(self.writers()), 1)

    def finish_resolution(self, count):
        head = self.h.git("rev-parse", "HEAD")
        target = self.h.git("rev-parse", "MERGE_HEAD")
        self.runner().sync_base(7, "合併 origin/agent")
        self.assertEqual(len(self.writers()), count)
        self.assertEqual(self.h.git("show", "-s", "--format=%P"), f"{head} {target}")
        task = self.drive.tasks[self.writers()[-1]][-1]
        self.assertIn(head, task)
        self.assertIn(target, task)

    def test_new_target_dispatches_writer_again(self):
        self.interrupt_after_resolution()
        self.h.git("merge", "--abort")
        self.h.advance_base("a = 6\n")
        self.h.start_merge()
        self.finish_resolution(2)

    def test_new_feature_head_dispatches_writer_again(self):
        self.interrupt_after_resolution()
        self.h.git("merge", "--abort")
        self.h.commit("bld-acct", "更新功能分支")
        self.h.start_merge()
        self.finish_resolution(2)

    def test_same_staged_merge_reuses_writer_result(self):
        self.interrupt_after_resolution()
        self.finish_resolution(1)

    def restore_one_conflict(self):
        self.interrupt_after_resolution()
        self.h.git("checkout", "-m", "--", history.OTHER)
        self.assertIn(history.OTHER, self.h.git("ls-files", "-u"))

    def test_cached_done_with_unresolved_file_dispatches_writer_again(self):
        self.restore_one_conflict()
        self.finish_resolution(2)

    def test_unresolved_after_one_retry_holds_before_builder(self):
        self.restore_one_conflict()
        self.resolve = False
        runner = self.runner()
        runner.sync_base(7, "合併 origin/agent")
        self.assertEqual(len(self.writers()), 2)
        self.assertEqual(names(self.drive)[-1], self.writers()[-1])
        self.assertIn("衝突", runner.verify(7)["blocker"])
        self.assertIn(history.OTHER, self.h.git("ls-files", "-u"))

    def rerun_reporting_conflict(self, interrupt_at=None):
        conflict = dict(GOOD_BUILD, status="red_conflict", blockers=self.paths)
        dispatch, handed = self.dispatch, []
        self.continued = False

        def report(argv):
            writer = "test-writer" in val(argv, "--name")
            if not writer:
                self.drive.on("builder", ok(GOOD_BUILD if handed else conflict))
                self.continued = self.continued or bool(handed)
            reply = dispatch(argv)
            if writer:
                handed.append(argv)
                if len(self.writers()) == interrupt_at:
                    raise lead_run.Waiting("中斷")
            return reply

        self.dispatch = report
        runner = self.runner()
        self.dispatch = dispatch
        try:
            runner.sync_base(7, "合併 origin/agent")
        except lead_run.Waiting:
            self.assertIsNotNone(interrupt_at)
        return runner

    def complete_reported_conflict(self, count):
        head = self.h.git("rev-parse", "HEAD")
        target = self.h.git("rev-parse", "MERGE_HEAD")
        self.rerun_reporting_conflict()
        self.assertEqual(len(self.writers()), count)
        self.assertTrue(self.continued)
        self.assertEqual(self.h.git("show", "-s", "--format=%P"), f"{head} {target}")

    def test_reported_conflict_with_new_target_reaches_the_writer(self):
        self.interrupt_after_resolution()
        self.h.git("merge", "--abort")
        self.h.advance_base("a = 6\n")
        self.h.start_merge()
        self.complete_reported_conflict(2)

    def test_reported_conflict_with_new_feature_head_reaches_the_writer(self):
        self.interrupt_after_resolution()
        self.h.git("merge", "--abort")
        self.h.commit("bld-acct", "更新功能分支")
        self.h.start_merge()
        self.complete_reported_conflict(2)

    def check_reported_hold(self, runner):
        self.assertEqual(len(self.writers()), 2)
        self.assertFalse(self.continued)
        self.assertIn("衝突", runner.verify(7)["blocker"])
        self.assertIn(history.OTHER, self.h.git("ls-files", "-u"))

    def test_reported_conflict_left_unresolved_is_retried_once(self):
        self.restore_one_conflict()
        self.complete_reported_conflict(2)

    def test_reported_conflict_still_unresolved_after_retry_holds(self):
        self.restore_one_conflict()
        self.resolve = False
        self.check_reported_hold(self.rerun_reporting_conflict())

    def test_rerun_after_failed_retry_holds_without_another_dispatch(self):
        self.restore_one_conflict()
        self.resolve = False
        self.check_reported_hold(self.rerun_reporting_conflict())
        self.check_reported_hold(self.rerun_reporting_conflict())

    def test_rerun_after_interrupted_retry_reuses_the_retry_result(self):
        self.restore_one_conflict()
        self.rerun_reporting_conflict(interrupt_at=2)
        self.assertEqual(len(self.writers()), 2)
        self.assertEqual(self.h.git("ls-files", "-u"), "")
        self.complete_reported_conflict(2)

    def test_restore_then_confirm_does_not_reuse_cached_red(self):
        self.merged = self.h.merge("a = 5\n")
        confirm = self.dispatch

        def restore(argv):
            if "test-writer" in val(argv, "--name") and not self.writers():
                self.drive(argv)
                self.h.put("a = 8\n", "tests/test_restored.py")
                red = self.h.commit("tw-acct", "test(x): red — 補回測試（#7）",
                                    "指令：\n  python3 -m unittest discover -s tests",
                                    "失敗輸出摘要：\n  FAIL: test_restored",
                                    "為何因預期原因失敗：\n  尚未補回行為", "對應 seam：x")
                return 0, json.dumps(ok(dict(WROTE, red_commits=[red]))[1])
            if "builder" in val(argv, "--name") and self.pr_body == GOOD_BODY:
                red = self.h.git("rev-parse", "HEAD")
                self.h.put("a = 8\n", "src/a.py")
                green = self.h.commit(val(argv, "--gh-user"), "fix(x): 補回行為（#7）",
                                      "指令：\n  python3 -m unittest discover -s tests",
                                      "通過輸出：\n  OK", f"Red: {red}")
                self.pr_body = GOOD_BODY.replace("無行為變更", f"| 紅燈 | 綠燈 |\n|---|---|\n| {red} | {green} |")
            return confirm(argv)

        self.dispatch = restore
        self.cache_results()
        runner = self.resumed()
        result = runner.verify(7)
        self.assertEqual(len(self.writers()), 2, result)
        self.assertIn("builder", names(self.drive)[1])
        self.h.check(("pass",))
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(runner.fix_rounds(), 0)

    def interrupt_push(self, restore=False):
        self.merged = self.h.merge("a = 5\n")
        self.remote = self.merged
        self.before_push = self.snapshot(12)
        dispatch = self.dispatch

        def interrupt(argv):
            if "builder" in val(argv, "--name"):
                raise lead_run.Waiting("推送前中斷")
            if restore and "test-writer" in val(argv, "--name"):
                self.drive(argv)
                self.h.put("a = 8\n", "tests/test_restored.py")
                red = self.h.commit("tw-acct", "test(x): red — 補回測試（#7）")
                return 0, json.dumps(ok(dict(WROTE, red_commits=[red]))[1])
            return dispatch(argv)

        self.dispatch = interrupt
        with self.assertRaises(lead_run.Waiting):
            self.push_runner().verify(7)
        self.pending = self.h.git("rev-parse", "HEAD")
        self.assertEqual(self.h.git("rev-parse", "HEAD^"), self.remote)

        def push(argv):
            reply = dispatch(argv)
            if "builder" in val(argv, "--name"):
                self.remote = self.h.git("rev-parse", "HEAD")
            return reply

        self.dispatch = push

    def push_runner(self):
        io = ResumeIOForRunner(dict(OPEN, headRefOid=self.remote),
                               [_comment(dict(_block("builder", "fix"), head_sha=self.merged))])
        runner = self.runner(io)
        io.github_waits = {}
        io.issue_comment_records = lambda issue: self.records
        io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_ref=runner.branch,
                                        head_sha=self.remote)
        runner.snapshot = lambda pr: self.before_push if self.remote == self.merged else self.snapshot(pr)
        run = runner.sh

        def sh(argv, timeout=None):
            if argv[0] == "git" and any(op in argv for op in ("rev-parse", "merge-base")):
                result = subprocess.run(argv, capture_output=True, text=True)
                return result.returncode, result.stdout
            return run(argv, timeout=timeout)

        runner.sh = sh
        self.assertEqual(runner.resume_state(7)["stage"], "verify")
        return runner

    def actual_status_runner(self):
        runner = self.push_runner()
        run = runner.sh

        def sh(argv, timeout=None):
            if argv[0] == "git" and "status" in argv:
                result = subprocess.run(argv, capture_output=True, text=True)
                return result.returncode, result.stdout
            return run(argv, timeout=timeout)

        runner.sh = sh
        return runner

    def check_writer_timeout(self, restore):
        self.merged = self.remote = self.h.merge("a = 5\n")
        self.before_push = self.snapshot(12)
        dispatch = self.dispatch

        def work(argv):
            if restore and "test-writer" in val(argv, "--name"):
                self.drive(argv)
                self.h.put("a = 8\n", "tests/test_restored.py")
                red = self.h.commit("tw-acct", "test(x): red — 補回測試（#7）")
                return 0, json.dumps(ok(dict(WROTE, red_commits=[red]))[1])
            return dispatch(argv)

        self.dispatch = work
        self.cache_results()
        cached = self.dispatch

        def timeout(argv):
            cached(argv)
            return 5, json.dumps({"agent_status": "running"})

        self.dispatch = timeout
        with self.assertRaises(lead_run.Waiting):
            self.push_runner().verify(7)
        pending = self.h.git("rev-parse", "HEAD")
        self.assertEqual(self.h.git("rev-parse", "HEAD^"), self.remote)
        recovered = []

        def resume(argv):
            if "builder" in val(argv, "--name"):
                self.drive(argv)
                raise lead_run.Waiting("收到續派任務")
            reply = cached(argv)
            if json.loads(reply[1]).get("cached"):
                recovered.append(val(argv, "--name"))
            return reply

        self.dispatch = resume
        try:
            result = self.push_runner().verify(7)
        except lead_run.Waiting:
            result = None
        self.assertEqual(names(self.drive)[1:], ["i7-codex-builder"], result)
        self.assertEqual(recovered, self.writers())
        if restore:
            self.assertIn(pending, self.drive.tasks["i7-codex-builder"][-1])

    def test_resume_after_confirmation_driver_timeout(self):
        self.check_writer_timeout(False)

    def test_resume_after_restored_red_driver_timeout(self):
        self.check_writer_timeout(True)

    def check_unknown_commit_after_timeout(self, restore=False, replace=False):
        self.merged = self.remote = self.h.merge("a = 5\n")
        self.before_push = self.snapshot(12)
        dispatch = self.dispatch

        def work(argv):
            if "builder" in val(argv, "--name"):
                self.drive(argv)
                raise lead_run.Waiting("收到續派任務")
            if not restore:
                return dispatch(argv)
            self.drive(argv)
            self.h.put("a = 8\n", "tests/test_restored.py")
            red = self.h.commit("tw-acct", "test(x): red — 補回測試（#7）")
            return 0, json.dumps(ok(dict(WROTE, red_commits=[red]))[1])

        self.dispatch = work
        self.cache_results()
        cached = self.dispatch

        def timeout(argv):
            cached(argv)
            return 5, json.dumps({"agent_status": "running"})

        self.dispatch = timeout
        with self.assertRaises(lead_run.Waiting):
            self.push_runner().verify(7)
        self.dispatch = cached
        pending = self.h.git("rev-parse", "HEAD")
        self.assertEqual(self.h.git("rev-parse", "HEAD^"), self.remote)
        if replace:
            self.h.git("reset", "--hard", self.remote)
        self.h.put("a = 9\n", "src/unknown.py")
        self.h.commit("other-acct", "fix(x): 來源不明的修改（#7）")

        def rerun():
            try:
                return self.push_runner().verify(7)
            except lead_run.Waiting:
                return {}

        stopped = rerun()
        self.assertEqual(names(self.drive), self.writers(), stopped)
        self.assertEqual(stopped.get("reason"), "coordinator_decision", stopped)
        self.h.git("reset", "--hard", pending)
        result = rerun()
        self.assertEqual(names(self.drive)[1:], ["i7-codex-builder"], result)

    def test_unknown_commit_before_confirmation_result_blocks_initial_push_and_retry(self):
        self.merged = self.remote = self.h.merge("a = 5\n")
        self.before_push = self.snapshot(12)
        confirm = self.dispatch

        def dispatch(argv):
            if "builder" in val(argv, "--name"):
                self.drive(argv)
                raise lead_run.Waiting("推送前中斷")
            reply = confirm(argv)
            if "test-writer" in val(argv, "--name"):
                self.assertEqual(self.h.git("rev-parse", "HEAD^"), self.remote)
                self.h.put("a = 9\n", "src/unknown.py")
                self.h.commit("other-acct", "fix(x): 來源不明的修改（#7）")
            return reply

        self.dispatch = dispatch
        self.cache_results()
        reasons = []
        for _ in range(2):
            try:
                reasons.append(self.push_runner().verify(7).get("reason"))
            except lead_run.Waiting:
                reasons.append("waiting")
        self.assertTrue(self.writers())
        self.assertEqual(names(self.drive), self.writers())
        self.assertEqual(reasons, ["coordinator_decision"] * 2)

    def add_unknown_commit_before_result(self, restore, below, unreported=False):
        self.merged = self.remote = self.h.merge("a = 5\n")
        self.before_push = self.snapshot(12)
        confirm = self.dispatch

        def unknown():
            if unreported:
                self.h.put("a = 9\n", "tests/test_unreported.py")
                self.h.commit("tw-acct", "test(x): red — 未回報的測試（#7）")
                return
            self.h.put("a = 9\n", "src/unknown.py")
            self.h.commit("other-acct", "fix(x): 來源不明的修改（#7）")

        def write(argv):
            if not restore:
                return confirm(argv)
            self.drive(argv)
            self.h.put("a = 8\n", "tests/test_restored.py")
            red = self.h.commit("tw-acct", "test(x): red — 補回測試（#7）")
            return 0, json.dumps(ok(dict(WROTE, red_commits=[red]))[1])

        def dispatch(argv):
            if "builder" in val(argv, "--name"):
                self.drive(argv)
                raise lead_run.Waiting("收到續派任務")
            if below:
                unknown()
            reply = write(argv)
            if not below:
                unknown()
            self.assertEqual(self.h.git("rev-parse", "HEAD~2"), self.remote)
            return reply

        self.dispatch = dispatch
        self.cache_results()

    def verify_twice(self):
        reasons = []
        for _ in range(2):
            try:
                reasons.append(self.push_runner().verify(7).get("reason"))
            except lead_run.Waiting:
                reasons.append("waiting")
        self.assertTrue(self.writers())
        self.assertEqual(names(self.drive), self.writers())
        return reasons

    def test_unknown_commit_under_confirmation_is_reported(self):
        self.add_unknown_commit_before_result(restore=False, below=True)
        self.assertEqual(self.verify_twice(), ["coordinator_decision"] * 2)

    def test_unknown_commit_under_restored_red_is_reported(self):
        self.add_unknown_commit_before_result(restore=True, below=True)
        self.assertEqual(self.verify_twice(), ["coordinator_decision"] * 2)

    def test_unreported_red_under_restored_red_is_reported(self):
        self.add_unknown_commit_before_result(restore=True, below=True, unreported=True)
        self.assertEqual(self.verify_twice(), ["coordinator_decision"] * 2)

    def check_unknown_commit_before_timeout(self, restore, below):
        self.add_unknown_commit_before_result(restore, below)
        cached, late = self.dispatch, []

        def timeout(argv):
            reply = cached(argv)
            if late:
                return reply
            late.append(argv)
            return 5, json.dumps({"agent_status": "running"})

        self.dispatch = timeout
        self.assertEqual(self.verify_twice()[-1], "coordinator_decision")

    def test_unknown_commit_over_confirmation_before_timeout_is_reported(self):
        self.check_unknown_commit_before_timeout(restore=False, below=False)

    def test_unknown_commit_under_confirmation_before_timeout_is_reported(self):
        self.check_unknown_commit_before_timeout(restore=False, below=True)

    def test_unknown_commit_over_restored_red_before_timeout_is_reported(self):
        self.check_unknown_commit_before_timeout(restore=True, below=False)

    def test_unknown_commit_under_restored_red_before_timeout_is_reported(self):
        self.check_unknown_commit_before_timeout(restore=True, below=True)

    def test_unknown_commit_over_confirmation_after_timeout_is_reported(self):
        self.check_unknown_commit_after_timeout()

    def test_unknown_commit_over_restored_red_after_timeout_is_reported(self):
        self.check_unknown_commit_after_timeout(restore=True)

    def test_unknown_commit_replacing_restored_red_after_timeout_is_reported(self):
        self.check_unknown_commit_after_timeout(restore=True, replace=True)

    def test_resume_pushes_only_the_recorded_confirmation_once(self):
        self.interrupt_push()
        self.h.git("checkout", "-b", "extra")
        self.h.commit("tw-acct", "test(x): premise — 確認合併（#7）")
        result = self.push_runner().verify(7)
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertEqual(names(self.drive), self.writers())
        self.h.git("checkout", "feature")
        push = self.dispatch

        def after_push(argv):
            reply = push(argv)
            if "builder" in val(argv, "--name"):
                raise lead_run.Waiting("推送後中斷")
            return reply

        self.dispatch = after_push
        try:
            result = self.push_runner().verify(7)
        except lead_run.Waiting:
            result = None
        self.assertEqual(self.remote, self.pending, result)
        self.dispatch = push
        result = self.push_runner().verify(7)
        self.assertEqual(self.remote, self.pending, result)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(names(self.drive)[1], "i7-codex-builder")
        self.assertEqual(names(self.drive).count("i7-codex-builder"), 1)

    def test_resume_returns_missing_builder_evidence_before_review(self):
        self.interrupt_push()
        evidence = dict(GOOD_BUILD["evidence"], green=False)
        self.drive.on("builder", ok(dict(GOOD_BUILD, evidence=evidence)))
        result = self.push_runner().verify(7)
        self.assertEqual(self.remote, self.pending)
        self.assertEqual(result.get("review"), "return", result)
        self.assertIn("綠燈", result["feedback"])
        self.assertEqual(names(self.drive)[1:], ["i7-codex-builder"])

    def test_dirty_builder_timeout_resumes_original_red_task(self):
        self.interrupt_push(restore=True)
        path = self.h.repo / "src" / "partial.py"
        builder = "i7-codex-builder"

        def timeout(argv):
            self.drive(argv)
            if len(self.drive.tasks[builder]) == 1:
                path.write_text("a = 9\n")
            return 5, json.dumps({"agent_status": "running"})

        self.dispatch = timeout
        with self.assertRaises(lead_run.Waiting):
            self.push_runner().verify(7)
        task = self.drive.tasks[builder][-1]
        self.assertIn(self.pending, task)
        try:
            result = self.actual_status_runner().verify(7)
        except lead_run.Waiting:
            result = None
        self.assertEqual(names(self.drive)[1:], [builder, builder], result)
        self.assertIsNone(result)
        self.assertEqual(self.drive.tasks[builder], [task, task])
        self.assertEqual(path.read_text(), "a = 9\n")
        self.assertIn("src/partial.py", self.h.git("status", "--porcelain", "--untracked-files=all"))

    def test_dirty_writer_timeout_resumes_original_task(self):
        self.merged = self.remote = self.h.merge("a = 5\n")
        self.before_push = self.snapshot(12)
        path = self.h.repo / "tests" / "partial.py"
        reds, kept = [], []

        def work(argv):
            self.drive(argv)
            if "builder" in val(argv, "--name"):
                raise lead_run.Waiting("收到續派任務")
            if not reds:
                self.h.put("a = 8\n", "tests/test_restored.py")
                reds.append(self.h.commit("tw-acct", "test(x): red — 補回測試（#7）"))
                path.write_text("a = 9\n")
                return 5, json.dumps({"agent_status": "running"})
            kept.append(path.read_text())
            path.unlink()
            return 0, json.dumps(ok(dict(WROTE, red_commits=reds))[1])

        self.dispatch = work
        with self.assertRaises(lead_run.Waiting):
            self.push_runner().verify(7)
        writer = self.writers()[0]
        try:
            result = self.actual_status_runner().verify(7)
        except lead_run.Waiting:
            result = None
        self.assertEqual(names(self.drive), [writer, writer, "i7-codex-builder"], result)
        first, second = self.drive.tasks[writer]
        self.assertEqual(first, second)
        self.assertEqual(kept, ["a = 9\n"])
        self.assertIn(reds[0], self.drive.tasks["i7-codex-builder"][-1])

    def test_completed_return_resumes_pending_push_then_reviews(self):
        self.remote = self.h.git("rev-parse", "HEAD")
        self.records = [{"author": "lead-acct", "body": "coordinator 決定（2026-12-30）\n\n決定：修正後再驗收\n"
                         "類型：return\n\n[decision:coordinator-0123456789]\n"}]
        confirm, builder = self.dispatch, "i7-codex-builder"

        def interrupt(argv):
            if val(argv, "--name") != builder:
                return confirm(argv)
            if self.merged:
                raise lead_run.Waiting("推送前中斷")
            reply = self.drive(argv)
            self.merged = self.remote = self.h.merge("a = 5\n")
            self.before_push = self.snapshot(12)
            return reply

        self.dispatch = interrupt
        with self.assertRaises(lead_run.Waiting):
            self.push_runner().verify(7)
        self.assertIn("修正後再驗收", self.drive.tasks[builder][0])
        pending = self.h.git("rev-parse", "HEAD")
        self.assertEqual(self.h.git("rev-parse", "HEAD^"), self.remote)
        before = len(self.drive.calls)

        def push(argv):
            reply = confirm(argv)
            if val(argv, "--name") == builder:
                self.remote = self.h.git("rev-parse", "HEAD")
            return reply

        self.dispatch = push
        result = self.push_runner().verify(7)
        self.assertEqual(self.remote, pending, result)
        self.assertEqual(names(self.drive)[before], builder)
        self.assertEqual(names(self.drive)[before:].count(builder), 1)
        self.assertEqual(result.get("review"), "pass", result)

    def test_resume_hands_restored_red_to_builder(self):
        self.interrupt_push(restore=True)

        def receive(argv):
            self.drive(argv)
            raise lead_run.Waiting("收到續派任務")

        self.dispatch = receive
        try:
            result = self.push_runner().verify(7)
        except lead_run.Waiting:
            result = None
        self.assertEqual(names(self.drive)[1:], ["i7-codex-builder"], result)
        self.assertIn(self.pending, self.drive.tasks["i7-codex-builder"][-1])

    def check_reported_then_pushed(self, restore_state):
        stopped = self.push_runner().verify(7)
        self.assertEqual(stopped.get("reason"), "coordinator_decision", stopped)
        self.assertEqual(names(self.drive), self.writers())
        restore_state()
        result = self.push_runner().verify(7)
        self.assertEqual(names(self.drive)[1:2], ["i7-codex-builder"], result)
        self.assertEqual(self.remote, self.pending, result)

    def test_resume_rejects_a_replacement_of_the_recorded_confirmation(self):
        self.interrupt_push()
        message = self.h.git("show", "-s", "--format=%B", self.pending)
        self.h.git("reset", "--hard", self.remote)
        self.h.put("a = 9\n", "tests/test_unknown.py")
        self.assertNotEqual(self.h.commit("tw-acct", message), self.pending)
        self.check_reported_then_pushed(lambda: self.h.git("reset", "--hard", self.pending))

    def test_resume_rejects_a_recorded_confirmation_diverged_from_the_pr(self):
        self.interrupt_push()
        self.h.git("checkout", "-b", "other", self.merged)
        self.remote = self.h.commit("bld-acct", "更新功能分支")
        self.h.git("checkout", "feature")
        self.check_reported_then_pushed(lambda: setattr(self, "remote", self.merged))

    def test_resume_after_restored_red_was_pushed_goes_to_the_writer(self):
        self.interrupt_push(restore=True)
        push = self.dispatch

        def implement(argv):
            self.assertIn("builder", val(argv, "--name"))
            self.h.put("a = 8\n", "src/a.py")
            self.h.commit("bld-acct", "fix(x): 補回行為（#7）", f"Red: {self.pending}")
            push(argv)
            raise lead_run.Waiting("推送後中斷")

        self.dispatch = implement
        try:
            result = self.push_runner().verify(7)
        except lead_run.Waiting:
            result = None
        self.assertEqual(self.h.git("rev-parse", f"{self.remote}^"), self.pending, result)

        def receive(argv):
            self.drive(argv)
            raise lead_run.Waiting("收到下一個任務")

        self.dispatch = receive
        with self.assertRaises(lead_run.Waiting):
            self.push_runner().verify(7)
        self.assertEqual(names(self.drive).count("i7-codex-builder"), 1)
        self.assertEqual(names(self.drive)[2:], self.writers()[1:])

    def test_confirmation_is_pushed_to_the_pr_before_review(self):
        self.check_push()

    def test_reuse_blocked_confirmation_until_head_changes(self):
        self.merged = self.h.merge("a = 5\n")
        confirm = self.dispatch

        def interrupted(argv):
            if "test-writer" in val(argv, "--name") and not self.writers():
                self.drive(argv)
                blocked = dict(WROTE, status="blocked_real", blockers=["核對中斷"], red_commits=[])
                return 0, json.dumps(ok(blocked)[1])
            return confirm(argv)

        self.dispatch = interrupted
        self.cache_results()
        first = self.resumed().verify(7)
        self.assertIn("核對中斷", first.get("blocker", ""), first)
        self.assertEqual(self.h.git("rev-parse", "HEAD"), self.merged)
        self.h.check(("fail",))
        same = self.resumed().verify(7)
        self.assertEqual(len(self.writers()), 1, same)
        self.assertIn("核對中斷", same.get("blocker", ""), same)
        self.h.check(("fail",))
        self.h.put("a = 9\n", "tests/test_added.py")
        self.h.commit("tw-acct", "test(x): premise — 更新案例（#7）", "原因：調整測試前提")
        runner = self.resumed()
        result = runner.verify(7)
        self.assertEqual(len(self.writers()), 2, result)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(runner.fix_rounds(), 0)
        self.h.check(("pass",))

    def test_interruption_without_result_dispatches_the_writer_again(self):
        self.merged = self.h.merge("a = 5\n")
        confirm = self.dispatch
        broken = [(5, {"status": "running", "agent_status": "idle"}),
                  (4, {"status": "failed", "error": "agent 已不存在"})]

        def interrupted(argv):
            if "test-writer" in val(argv, "--name") and broken:
                self.drive(argv)
                code, data = broken.pop(0)
                return code, json.dumps(data)
            return confirm(argv)

        self.dispatch = interrupted
        self.cache_results()
        with self.assertRaises(lead_run.Waiting):
            self.resumed().verify(7)
        stopped = self.resumed().verify(7)
        self.assertIn("agent 已不存在", stopped.get("blocker", ""), stopped)
        self.assertEqual(self.h.git("rev-parse", "HEAD"), self.merged)
        self.assertEqual(names(self.drive), self.writers())
        self.h.check(("fail",))
        runner = self.resumed()
        result = runner.verify(7)
        self.assertEqual(len(self.writers()), 3, result)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(runner.fix_rounds(), 0)
        self.h.check(("pass",))

    def test_new_decision_after_writer_blocked_reaches_the_writer(self):
        self.merged = self.h.merge("a = 5\n")
        confirm = self.dispatch

        def blocked_first(argv):
            if "test-writer" in val(argv, "--name") and not self.writers():
                self.drive(argv)
                blocked = dict(WROTE, status="blocked_real", blockers=["雙方斷言互斥"], red_commits=[])
                return 0, json.dumps(ok(blocked)[1])
            return confirm(argv)

        self.dispatch = blocked_first
        self.cache_results()
        first = self.resumed().verify(7)
        self.assertIn("雙方斷言互斥", first.get("blocker", ""), first)
        runner = self.resumed()
        runner.io.issue_comment_records = lambda issue: [{"author": "lead-acct", "body": DECISION}]
        result = runner.verify(7)
        self.assertEqual(len(self.writers()), 2, result)
        self.assertIn("補經 verify CLI 的正向案例", self.drive.tasks[self.writers()[1]][-1])
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(runner.fix_rounds(), 0)
        self.h.check(("pass",))

    def check_missing_path(self, target):
        self.h.start_merge()
        self.h.put("a = 5\n", history.OTHER)
        self.h.git("rm", "-f", history.PATH)
        if target:
            self.h.put("a = 2\n", target)
        merged = self.h.commit("bld-acct", "Merge branch 'agent' into feature")
        present = [history.OTHER] + ([target] if target else [])
        self.h.confirm(*[(merged, self.h.blob(merged, p), p) for p in present])
        self.h.check(("fail",))
        blocked = dict(WROTE, status="blocked_real", blockers=["原路徑缺檔，無法核對"], red_commits=[])
        self.drive.on("test-writer", ok(blocked))
        runner = self.resumed()
        result = self.settle(runner)
        self.assertEqual(runner.fix_rounds(), 0, result)
        self.assertEqual(len(self.writers()), 1, result)
        self.assertEqual(names(self.drive), self.writers())
        task = self.drive.tasks[self.writers()[0]][0]
        self.assertIn(merged, task)
        self.assertIn(history.PATH, task, "任務缺少原路徑")
        self.assertIn("補回", task)
        self.assertIn("原路徑缺檔", result.get("blocker", ""), result)
        self.h.check(("fail",))

    def test_missing_path_and_unconfirmed_file_share_the_first_writer_task(self):
        self.h.start_merge()
        self.h.put("a = 5\n", history.OTHER)
        self.h.git("rm", "-f", history.PATH)
        merged = self.h.commit("bld-acct", "Merge branch 'agent' into feature")
        blocked = dict(WROTE, status="blocked_real", blockers=["原路徑缺檔，無法核對"], red_commits=[])
        self.drive.on("test-writer", ok(blocked))
        runner = self.resumed()
        result = self.settle(runner)
        self.assertEqual(names(self.drive), self.writers())
        self.assertEqual(len(self.writers()), 1, result)
        task = self.drive.tasks[self.writers()[0]][0]
        self.assertIn(f"Merge-Proof: {merged} {self.h.blob(merged, history.OTHER)} {history.OTHER}", task)
        self.assertIn(history.PATH, task, "任務缺少原路徑")
        self.assertIn("原路徑缺檔", result.get("blocker", ""), result)
        self.assertEqual(runner.fix_rounds(), 0)
        self.h.check(("fail",))

    def test_deleted_test_routes_to_writer(self):
        self.check_missing_path(None)

    def test_renamed_test_routes_to_writer(self):
        self.check_missing_path("tests/test_moved.py")

    def test_partial_confirmation_requires_a_second_push(self):
        self.check_push(partial=True)

    def check_push(self, partial=False):
        self.merged = self.h.merge("a = 5\n")
        pushed, reviewed = [self.merged], []
        local, reply_to = self.snapshot, self.dispatch

        def remote(pr):
            snap = local(pr)
            shas = [c["sha"] for c in snap["commits"]]
            return dict(snap, head_sha=pushed[-1], commits=snap["commits"][:shas.index(pushed[-1]) + 1])

        def dispatch(argv):
            if partial and "test-writer" in val(argv, "--name") and not self.writers():
                reply = self.drive(argv)
                path = self.paths.pop(0)
                self.h.confirm((self.merged, self.h.blob(self.merged, path), path))
                return reply
            reply = reply_to(argv)
            if "builder" in val(argv, "--name"):
                pushed.append(self.h.git("rev-parse", "HEAD"))
            elif "review" in val(argv, "--name"):
                reviewed.append(pushed[-1])
            return reply

        self.snapshot, self.dispatch = remote, dispatch
        if partial:
            self.cache_results()
        runner = self.resumed()
        run = runner.sh

        def sh(argv, timeout=None):
            if any(str(a).endswith("push_branch.py") for a in argv):
                pushed.append(self.h.git("rev-parse", "HEAD"))
            return run(argv, timeout=timeout)

        runner.sh = sh
        result = self.settle(runner)
        self.assertIn("test-writer", names(self.drive)[0])
        if partial:
            self.assertEqual(len(self.writers()), 2, result)
            self.assertEqual(len(set(pushed)), 3, result)
            self.assertEqual(runner.fix_rounds(), 0)
        else:
            self.assertEqual(len(self.writers()), 1, result)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(set(reviewed), {self.h.git("rev-parse", "HEAD")})
        self.assertNotEqual(reviewed[0], self.merged)
