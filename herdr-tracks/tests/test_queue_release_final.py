import json
import multiprocessing
import unittest

import _paths
import lead
import lead_io
from test_final_gate_queue import Forge, execute
from test_merge_binding import BIND, io_for, view
from test_merge_conflict_queue import status, with_graphql


class QueueForge(Forge):
    queued = False
    confirmed = False

    def reply(self, cmd, env=None):
        op = cmd[1:3]
        if self.issue == 7 and self.head.startswith("a"):
            if op == ["pr", "merge"]:
                self.queued = True
                return 0, ""
            if op == ["api", "graphql"] and not any("pageInfo" in arg for arg in cmd):
                if self.confirmed:
                    return status(mergeable="CONFLICTING", mss="DIRTY", reason="CONFLICT")
                self.confirmed = self.queued
                return status(entry="QUEUED" if self.queued else None)
            if op == ["pr", "view"] and self.confirmed:
                self.pause("queued")
        return super().reply(cmd, env)


def worker(ws, n, pipe):
    forge = QueueForge(n, n + 5, 0)

    def pause(event):
        pipe.send(event)
        pipe.recv()

    def observe(event):
        if event == "final":
            pause(event)
        elif event in ("builder", "spec"):
            pipe.send(event)

    def run(issue, io, **kwargs):
        io.queue_runs_tests = True
        return lead.run_issue(issue, io, **kwargs)

    forge.pause = pause
    code, result = execute(ws, forge, observe, run_issue=run)
    pipe.send((code, result))


class QueueReleaseTest(unittest.TestCase):
    def test_second_final_starts_while_queued_and_retry_waits(self):
        ws = _paths.tmpdir()
        ctx = multiprocessing.get_context("spawn")

        def start(n):
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=worker, args=(ws, n, child))
            proc.start()
            child.close()
            self.addCleanup(parent.close)
            self.addCleanup(proc.join, 5)
            self.addCleanup(proc.kill)
            return parent

        def expect(pipe, event):
            self.assertTrue(pipe.poll(5), f"等待 {event} 逾時")
            self.assertEqual(pipe.recv(), event)

        first = start(7)
        expect(first, "spec")
        expect(first, "final")
        first.send(True)
        expect(first, "queued")
        second = start(8)
        expect(second, "spec")
        expect(second, "final")
        first.send(True)
        expect(first, "builder")
        expect(first, "spec")
        self.assertFalse(first.poll(0.5), "第二個 PR 還在把關，第一個 PR 卻已重新進入")
        second.send(True)
        self.assertTrue(second.poll(5))
        self.assertEqual(second.recv()[0], 0)
        expect(first, "final")
        first.send(True)
        self.assertTrue(first.poll(5))
        self.assertEqual(first.recv()[0], 0)

    def test_release_only_after_confirmed_entry_with_queue_tests(self):
        for queue, enabled in [(False, True), (True, False), (True, True)]:
            with self.subTest(queue=queue, enabled=enabled):
                entry = "QUEUED" if queue else None
                io, run, _ = with_graphql(
                    io_for([view(), view(), view(state="MERGED")]),
                    [status(queue=queue), status(queue=queue, entry=entry)])
                io.queue_runs_tests = enabled
                releases = []

                def release():
                    commands = [cmd[1:3] for cmd in run.cmds()]
                    after_merge = commands[commands.index(["pr", "merge"]) + 1:]
                    releases.append((["api", "graphql"] in after_merge, ["pr", "view"] in after_merge))

                io.release_final = release
                self.assertEqual(io.merge(7, BIND)["pr"], 12)
                self.assertEqual(releases, [(True, False)] if queue and enabled else [])

    def test_lock_is_kept_until_a_later_poll_confirms_the_entry(self):
        unreadable = (1, "HTTP 502")
        rejected = (1, json.dumps({"errors": [{"message": "Pull request is not mergeable"}]}))
        for name, after_merge, enqueue, expected in [
            ("confirmed later", [unreadable, status(entry="QUEUED")], rejected, [True]),
            ("never confirmed", [unreadable], rejected, []),
            ("enqueue rejected", [status()], rejected, []),
        ]:
            with self.subTest(name):
                io, run, _ = with_graphql(io_for([view(), view(), view(state="MERGED")]),
                                          [status(), *after_merge], enqueue=enqueue)
                io.queue_runs_tests = True
                releases = []

                def release():
                    commands = [cmd[1:3] for cmd in run.cmds()]
                    polls = commands[commands.index(["pr", "merge"]):].count(["api", "graphql"])
                    releases.append(polls >= 2)

                io.release_final = release
                if name == "enqueue rejected":
                    with self.assertRaisesRegex(lead_io.MergeError, "Pull request is not mergeable"):
                        io.merge(7, BIND)
                else:
                    self.assertEqual(io.merge(7, BIND)["pr"], 12)
                self.assertEqual(releases, expected)
