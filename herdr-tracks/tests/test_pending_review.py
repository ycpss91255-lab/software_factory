import json
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch

import _paths
import round_restart
import test_final_gate_queue as queue
from test_lead_run import finding


class PendingReviewTest(unittest.TestCase):
    def test_incomplete_previous_round_blocks_older_pending_review(self):
        shared = dict(pr=12, patch_id="p1", decision="d1")
        state = {"rounds": {
            "1": dict(shared, head="a" * 40, stages={"code_review": "pass"}),
            "2": dict(shared, head="b" * 40, stages={}),
        }}
        self.assertIsNone(round_restart.reusable_verdict(state, 3, 12, "p1", decision="d1"))

    def test_only_matching_passed_first_stage_is_reusable(self):
        rec = dict(pr=12, head="a" * 40, patch_id="p1", decision="d1", stages={"code_review": "pass"})
        for change in [dict(pr=13), dict(head=None), dict(patch_id=None), dict(patch_id="p2"),
                       dict(decision="d2"), dict(stages={}), dict(stages={"code_review": "return"}), {}]:
            with self.subTest(change=change):
                state = {"rounds": {"1": dict(rec, **change)}}
                found = round_restart.reusable_verdict(state, 2, 12, "p1", decision="d1")
                if change:
                    self.assertIsNone(found)
                else:
                    self.assertIsNotNone(found)
                    self.assertEqual(found[0], 1)


class RecordingForge(queue.Forge):
    def __init__(self):
        super().__init__(7, 12, 1)
        self.messages = []
        self.fail_suite = False
        self.stop_before_merge = False
        self.decision = False

    def reply(self, cmd, env=None):
        if self.decision and cmd[1:3] == ["issue", "view"] and ".comments" in cmd[-1]:
            return 0, json.dumps([dict(author="lead-acct", body="決定：更新驗收範圍\n\n[decision:owner-1]\n")])
        if self.stop_before_merge and cmd[1:3] == ["pr", "merge"]:
            raise KeyboardInterrupt
        rc, body = super().reply(cmd, env)
        if (self.fail_suite and "sync" in self.events and any("/statuses" in arg for arg in cmd)
                and self.suited == self.head):
            body = body.replace("success", "failure").replace("exit 0", "exit 1")
        return rc, body

    def __call__(self, cmd, env=None, stdin=None):
        if cmd[1:3] == ["issue", "comment"]:
            self.messages.append(stdin)
        return super().__call__(cmd, env, stdin)


class SyncReviewTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.forge = RecordingForge()
        self.sent = []
        factory = queue.chain_drive

        def recording_drive(*args):
            drive = factory(*args)

            def dispatch(argv):
                self.sent.append((self.forge.head[0], queue.val(argv, "--name")))
                return drive(argv)

            dispatch.tasks = drive.tasks
            dispatch.on = drive.on
            return dispatch

        self.enterContext(patch.object(queue, "chain_drive", recording_drive))

    def new_head_roles(self):
        return [name.split("-", 2)[2].removesuffix("-r2") for head, name in self.sent if head == "b"]

    def test_queued_pass_survives_restarts_and_review_task_upgrade(self):
        forge = self.forge
        forge.pause_sync = True

        def stop(event):
            if event == "sync":
                raise KeyboardInterrupt

        forge.observe = stop
        state = Path(self.ws, ".box/lead-7.state.json")

        def reach_queue():
            try:
                result = queue.execute(self.ws, forge, patch_id_fn=lambda: "same")
            except KeyboardInterrupt:
                return json.loads(state.read_text())["rounds"]["1"]["stages"]
            self.fail(f"未接續排隊：{result}，{forge.messages[-2:]}")

        stages = reach_queue()
        self.assertEqual(stages["code_review"], "pass")
        self.assertTrue(stages["first_stage"]["clean"])
        roles = ("review-spec", "review-standards", "tester")
        first = {name for _, name in self.sent if any(role in name for role in roles)}
        self.assertEqual(len(first), 3)
        factory = queue.chain_drive

        def upgraded_drive(*args):
            drive = factory(*args)
            suggestion = dict(file="a.py", issue="補充範例", fix="新增說明", severity="major")
            drive.on("review-spec", queue.ok(finding("spec", [suggestion])))
            return drive

        for attempt in range(1, 4):
            with self.subTest(attempt=attempt):
                self.sent.clear()
                with patch.object(queue, "chain_drive", upgraded_drive if attempt > 1 else factory), \
                        patch.dict(queue.TWO, language="en" if attempt > 1 else "zh-TW"):
                    resumed = reach_queue()
                self.assertEqual(forge.events.count("sync"), attempt + 1)
                self.assertEqual(resumed["first_stage"], stages["first_stage"])
                self.assertEqual([name for _, name in self.sent if any(role in name for role in roles)], [])

    def first_stage_roles(self):
        return [name.split("-", 2)[2] for _, name in self.sent
                if any(role in name for role in ("review-spec", "review-standards", "tester"))]

    def interrupt_at(self, stop):
        def interrupt(event):
            if event == stop:
                raise KeyboardInterrupt

        self.forge.behind = 0
        with self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, self.forge, interrupt, patch_id_fn=lambda: "same")
        self.sent.clear()

    def test_restart_during_final_finishes_same_round_with_first_stage_suggestion(self):
        found = dict(file="a.py", issue="邊界輸入崩潰", fix="補判斷", severity="major")
        factory, drives = queue.chain_drive, []

        def drive_with_finding(*args):
            drives.append(factory(*args))
            drives[-1].on("review-spec", queue.ok(finding("spec", [found])))
            return drives[-1]

        with patch.object(queue, "chain_drive", drive_with_finding):
            self.interrupt_at("final")
            code, result = queue.execute(self.ws, self.forge, patch_id_fn=lambda: "same")
        self.assertEqual(code, 0, result)
        self.assertTrue(self.forge.merged)
        self.assertEqual(self.first_stage_roles(), [])
        final = next(tasks[-1] for name, tasks in drives[-1].tasks.items() if "review-final" in name)
        self.assertIn("邊界輸入崩潰", final)

    def test_same_head_restart_reviews_again_when_target_or_record_differs(self):
        for changed in ("decision", "patch", "pr", "record"):
            with self.subTest(changed=changed):
                self.ws = _paths.tmpdir()
                self.forge = forge = RecordingForge()
                self.interrupt_at("final")
                head = forge.head
                forge.decision = changed == "decision"
                forge.pr += changed == "pr"
                if changed == "record":
                    box = str(Path(self.ws, ".box"))
                    rounds = round_restart.read_state(box, 7)["rounds"]
                    del rounds["1"]["stages"]["first_stage"]
                    round_restart.update_state(box, 7, rounds=rounds)
                pid = "different" if changed == "patch" else "same"
                code, result = queue.execute(self.ws, forge, patch_id_fn=lambda: pid)
                self.assertEqual(code, 0, result)
                self.assertEqual(forge.head, head)
                suffix = "" if changed == "record" else "-r2"
                self.assertCountEqual(self.first_stage_roles(),
                                      [role + suffix for role in ("review-spec", "review-standards", "tester")])

    def test_restart_before_first_stage_completes_continues_same_round(self):
        factory = queue.chain_drive

        def stopping_drive(*args):
            drive = factory(*args)

            def dispatch(argv):
                if "claude-tester" in queue.val(argv, "--name"):
                    raise KeyboardInterrupt
                return drive(argv)

            dispatch.tasks, dispatch.on = drive.tasks, drive.on
            return dispatch

        self.forge.behind = 0
        with patch.object(queue, "chain_drive", stopping_drive), self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, self.forge, patch_id_fn=lambda: "same")
        self.assertEqual(self.first_stage_roles(), ["review-spec", "review-standards"])
        self.sent.clear()
        code, result = queue.execute(self.ws, self.forge, patch_id_fn=lambda: "same")
        self.assertEqual(code, 0, result)
        self.assertIn("tester", self.first_stage_roles())
        self.assertFalse([role for role in self.first_stage_roles() if role.endswith("-r2")])

    def test_sync_reuses_first_stage_once_across_restart(self):
        forge = self.forge
        forge.stop_before_merge = True
        with self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, forge, patch_id_fn=lambda: "same")
        forge.stop_before_merge = False
        code, result = queue.execute(self.ws, forge, patch_id_fn=lambda: "same")
        self.assertEqual(code, 0, result)
        self.assertEqual([e for e in forge.events if e != "compare"],
                         ["suite-a", "final-a", "sync", "suite-b", "merge"])
        self.assertEqual([head for head, name in self.sent if "review-final" in name], ["a"])
        self.assertEqual(self.new_head_roles(), [])
        self.assertEqual(sum("沿用第 1 輪" in body for body in forge.messages if body), 1)
        state = json.loads(Path(self.ws, ".box/lead-7.state.json").read_text())
        self.assertEqual(state["rounds"]["2"].get("reused_from"), 1)
        self.assertEqual(state.get("fix_rounds", 0), 0)

    def test_failed_suite_blocks_merge_after_reuse(self):
        self.forge.fail_suite = True

        def stop_at_fix(event):
            if event == "builder":
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, self.forge, stop_at_fix, patch_id_fn=lambda: "same")
        self.assertIn("suite-b", self.forge.events)
        self.assertFalse(self.forge.merged)
        self.assertFalse(set(self.new_head_roles()) & {"review-spec", "review-standards", "tester"})

    def test_resume_reuses_only_completed_review_with_same_patch_and_decision(self):
        for stop, changed in (("spec", None), ("sync", "decision"), ("sync", "patch"), ("sync", None)):
            with self.subTest(stop=stop, changed=changed):
                ws = _paths.tmpdir()
                self.sent.clear()
                self.forge = RecordingForge()
                self.forge.pause_sync = True

                def interrupt(event):
                    if event == stop:
                        raise KeyboardInterrupt

                self.forge.observe = interrupt
                with self.assertRaises(KeyboardInterrupt):
                    queue.execute(ws, self.forge, interrupt, patch_id_fn=lambda: "same")
                self.forge.advance()
                self.forge.decision = changed == "decision"
                pid = "different" if changed == "patch" else "same"
                code, result = queue.execute(ws, self.forge, patch_id_fn=lambda: pid)
                self.assertEqual(code, 0, result)
                expected = ["review-final"]
                if stop == "spec" or changed:
                    expected.extend(["review-spec", "review-standards", "tester"])
                self.assertCountEqual(self.new_head_roles(), expected)

    def test_final_repeating_finding_after_reuse_stops_second_fix(self):
        bug = "parse() 未檢查空字串"
        verdict = dict(verdict="fixes", summary=bug, fixes=[dict(issue=bug, needs_decision="none")],
                       return_reasons=["defect"])
        for behind in (0, 1):
            with self.subTest(behind=behind):
                self.sent.clear()
                self.forge = forge = RecordingForge()
                forge.behind = behind

                def pid():
                    return f"patch-{forge.events.count('builder')}"

                def observe(event):
                    if forge.events.count("builder") > 1:
                        raise KeyboardInterrupt

                def run(n, io, max_failures):
                    return queue.lead.run_issue(n, io, max_failures=2)

                with suppress(KeyboardInterrupt):
                    queue.execute(_paths.tmpdir(), forge, observe, verdict, patch_id_fn=pid, run_issue=run)
                self.assertEqual(forge.events.count("builder"), 1, "同一問題第二次退回仍再派 builder")
                self.assertFalse(forge.merged)
                self.assertIn("同一問題第二次審查退回", "\n".join(body or "" for body in forge.messages))

    def test_reused_round_repeating_fixed_finding_stops_second_fix(self):
        bug = "parse() 未檢查空字串"
        verdict = dict(verdict="fixes", summary=bug, fixes=[dict(issue=bug, needs_decision="none")],
                       return_reasons=["defect"])
        forge = self.forge
        forge.behind = 0

        def observe(event):
            if event == "builder":
                forge.behind = 2
                if forge.events.count("builder") > 1:
                    raise KeyboardInterrupt

        def run(n, io, max_failures):
            return queue.lead.run_issue(n, io, max_failures=2)

        with suppress(KeyboardInterrupt):
            queue.execute(self.ws, forge, observe, verdict, run_issue=run,
                          patch_id_fn=lambda: f"patch-{forge.events.count('builder')}")
        self.assertEqual(forge.events.count("builder"), 1, "同一問題第二次退回仍再派 builder")
        self.assertFalse(forge.merged)
        self.assertIn("同一問題第二次審查退回", "\n".join(body or "" for body in forge.messages))

    def merge_with_finding(self, behind, **evidence):
        found = dict(file="a.py", issue="邊界輸入崩潰", fix="補判斷", severity="major", **evidence)
        factory, drives = queue.chain_drive, []

        def drive_with_finding(*args):
            drives.append(factory(*args))
            drives[-1].on("review-spec", queue.ok(finding("spec", [found])))
            return drives[-1]

        self.sent.clear()
        self.forge = RecordingForge()
        self.forge.behind = behind
        with patch.object(queue, "chain_drive", drive_with_finding):
            code, result = queue.execute(_paths.tmpdir(), self.forge, patch_id_fn=lambda: "same")
        self.assertEqual(code, 0, result)
        self.assertEqual(self.forge.events.count("sync"), behind)
        self.assertEqual(sum("review-spec" in name for _, name in self.sent), 1)
        return next(tasks[-1] for name, tasks in drives[0].tasks.items() if "review-final" in name)

    def test_first_stage_suggestion_reaches_final_after_reuse(self):
        for behind in (0, 1):
            with self.subTest(behind=behind):
                self.assertIn("邊界輸入崩潰", self.merge_with_finding(behind))

    def test_first_stage_known_issue_reaches_closing_note_after_reuse(self):
        proof = dict(reproduces=True, command="python3 -I x.py", output="KeyError", sha="0f1e2d3c4b5a")
        for behind in (0, 1):
            with self.subTest(behind=behind):
                self.merge_with_finding(behind, base=proof)
                self.assertIn("邊界輸入崩潰", self.forge.messages[-1])


class RemoteForge(queue.GitForge):
    def __init__(self, ws):
        super().__init__(ws, file_changes=True)
        self.messages = []
        self.move_base("first.txt")

    def move_base(self, name):
        queue.git(self.remote, "switch", "agent")
        (self.remote / name).write_text("upstream\n")
        queue.git(self.remote, "add", name)
        queue.git(self.remote, "commit", "-m", name)
        self.behind = 1

    def __call__(self, cmd, env=None, stdin=None):
        if cmd[1:3] == ["issue", "comment"]:
            self.messages.append(stdin or "")
        return super().__call__(cmd, env, stdin)


class PendingFinalTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.forge = RemoteForge(self.ws)
        self.specs = []

        def die(event):
            self.count(event)
            if event == "final":
                self.forge.reviewed = None
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, self.forge, die, real_patch_id=True)

    def count(self, event):
        if event == "spec":
            self.specs.append(self.forge.head)

    def resume(self):
        code, result = queue.execute(self.ws, self.forge, self.count, real_patch_id=True)
        self.assertEqual(len(self.specs), 1, "內容相同卻重派第一段")
        self.assertEqual(code, 0, result)
        self.assertTrue(self.forge.merged)
        self.assertEqual(self.forge.dispatched[-1], (self.forge.head, self.forge.head))
        self.assertEqual(len(self.forge.dispatched), len(set(self.forge.dispatched)))
        return json.loads(Path(self.ws, ".box/lead-7.state.json").read_text())["rounds"]

    def notes(self, kind, rnd):
        return sum(f"<!-- herdr-tracks:review-{kind}:{rnd} " in body for body in self.forge.messages)

    def test_interrupted_final_resumes_same_round_without_repeating(self):
        rounds = self.resume()
        self.assertEqual(self.forge.events.count("sync"), 1)
        self.assertEqual(sorted(rounds), ["1", "2"])
        self.assertEqual(rounds["2"].get("reused_from"), 1)
        self.assertEqual(self.notes("reuse", 2), 1)
        self.assertLessEqual(self.notes("round", 2), 1)

    def test_second_base_move_while_pending_reuses_again(self):
        self.forge.move_base("second.txt")
        rounds = self.resume()
        later = sorted(map(int, rounds))[1:]
        self.assertEqual(len(later), self.forge.events.count("sync"))
        self.assertTrue(later)
        for rnd in later:
            self.assertIn(rounds[str(rnd)].get("reused_from"), range(1, rnd))
            self.assertEqual(self.notes("reuse", rnd), 1)
