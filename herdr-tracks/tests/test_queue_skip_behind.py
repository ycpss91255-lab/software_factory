import unittest

import _paths
import lead
import lead_io
from test_final_gate_queue import Forge, execute, since
from test_lead_io import mk
from test_merge_conflict_queue import status
from test_two_stage_review import FINAL_FIXES, FINAL_PASS


class QueueForge(Forge):
    def __init__(self, queue=True, conflict=False, mss="CLEAN"):
        super().__init__(7, 12, 1, conflict)
        self.queue = queue
        self.mss = mss

    def reply(self, cmd, env=None):
        if cmd[1:3] == ["api", "graphql"] and any("mergeQueue(branch:" in a for a in cmd):
            if self.queue is None:
                return 1, "HTTP 503"
            if self.conflict and self.behind:
                return status(mergeable="CONFLICTING", mss="DIRTY", sha=self.head)
            return status(state="MERGED" if self.merged else "OPEN", queue=self.queue,
                          mss=self.mss if self.behind else "CLEAN", sha=self.head)
        return super().reply(cmd, env)


class QueueSyncTest(unittest.TestCase):
    def flow(self, forge, enabled=True):
        def run(n, io, **kwargs):
            io.queue_runs_tests = enabled
            return lead.run_issue(n, io, **kwargs)

        code, result = execute(_paths.tmpdir(), forge, run_issue=run)
        self.assertEqual(code, 0, result)
        return [event for event in forge.events if event != "compare"]

    def test_queue_tests_keep_behind_head_through_final(self):
        for state in ("CLEAN", "BEHIND"):
            with self.subTest(state=state):
                forge = QueueForge(mss=state)
                original = forge.head
                events = self.flow(forge)
                updates = [cmd for cmd, _ in forge.calls if any(a.endswith("/update-branch") for a in cmd)]
                self.assertEqual((events, forge.head, updates),
                                 (["suite-a", "final-a", "merge"], original, []))

    def test_conflict_needs_builder_before_merge(self):
        self.assertEqual(since(self.flow(QueueForge(conflict=True)), "builder"),
                         ["builder", "suite-b", "final-b", "merge"])

    def test_sync_before_merge_without_confirmed_queue_tests(self):
        for queue, enabled in ((False, True), (None, True), (True, False)):
            with self.subTest(queue=queue, enabled=enabled):
                self.assertEqual(since(self.flow(QueueForge(queue), enabled), "sync"),
                                 ["sync", "suite-b", "final-b", "merge"])

    def test_unconfirmed_queue_requires_current_base(self):
        for queue in (False, None):
            with self.subTest(queue=queue):
                forge = QueueForge(queue)
                io, _ = mk(forge)
                io.queue_runs_tests = True
                with self.assertRaises(lead_io.StaleBaseError):
                    io.require_current_base(forge.pr, "agent", forge.head, retry_transient=True)

    def test_conflict_found_after_unknown_read_needs_builder_before_merge(self):
        self.assertEqual(since(self.flow(LateConflictForge(conflict=True)), "builder"),
                         ["builder", "suite-b", "final-b", "merge"])


class LateConflictForge(QueueForge):
    unread = True

    def reply(self, cmd, env=None):
        if self.unread and any("mergeQueue(branch:" in a for a in cmd):
            self.unread = False
            return status(mergeable="UNKNOWN", mss="UNKNOWN", sha=self.head)
        return super().reply(cmd, env)


class FailedSuiteForge(QueueForge):
    def reply(self, cmd, env=None):
        rc, out = super().reply(cmd, env)
        if any("/statuses" in a for a in cmd):
            out = out.replace('"success"', '"failure"').replace("(exit 0)", "(exit 1)")
        return rc, out


class QueueStopTest(unittest.TestCase):
    def stopped(self, forge, enabled=True, verdict=FINAL_PASS):
        def run(n, io, **kwargs):
            io.queue_runs_tests = enabled
            return lead.run_issue(n, io, **kwargs)

        code, result = execute(_paths.tmpdir(), forge, verdict=verdict, run_issue=run)
        self.assertNotEqual(code, 0, result)
        self.assertNotIn("merge", forge.events)
        return [event for event in forge.events if event != "compare"]

    def test_non_boolean_setting_syncs_and_retests(self):
        for value in ("true", 1):
            with self.subTest(value=value):
                self.assertEqual(since(self.stopped(QueueForge(), value), "sync")[:2], ["sync", "suite-b"])

    def test_failed_suite_stops_before_final_and_merge(self):
        events = self.stopped(FailedSuiteForge())
        self.assertTrue([event for event in events if event.startswith("suite-")])
        self.assertFalse([event for event in events if event.startswith("final-")])

    def test_returned_final_is_not_merged(self):
        events = self.stopped(QueueForge(), verdict=FINAL_FIXES)
        self.assertTrue([event for event in events if event.startswith("final-")])
