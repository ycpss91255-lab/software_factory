import json
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths
import round_restart
import test_final_gate_queue as queue


class PendingReviewTest(unittest.TestCase):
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
        if self.fail_suite and any("/statuses" in arg for arg in cmd) and self.suited == self.head:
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

    def test_sync_reuses_first_stage_once_across_restart(self):
        forge = self.forge
        forge.stop_before_merge = True
        with self.assertRaises(KeyboardInterrupt):
            queue.execute(self.ws, forge, patch_id_fn=lambda: "same")
        forge.stop_before_merge = False
        code, result = queue.execute(self.ws, forge, patch_id_fn=lambda: "same")
        self.assertEqual(code, 0, result)
        self.assertEqual([e for e in forge.events if e != "compare"], ["sync", "suite-b", "final-b", "merge"])
        self.assertEqual(self.new_head_roles(), ["review-final"])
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
