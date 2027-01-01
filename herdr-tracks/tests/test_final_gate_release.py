import json
import multiprocessing
from pathlib import Path
import unittest

import _paths
import test_final_gate_queue as queue


class TargetForge(queue.Forge):
    target = "agent"

    def reply(self, cmd, env=None):
        rc, out = super().reply(cmd, env)
        return rc, out.replace('"baseRefName": "agent"', f'"baseRefName": "{self.target}"')


def worker(ws, n, channel, target, behind, conflict):
    forge = TargetForge(n, n + 5, behind, conflict)
    forge.target = target

    def observe(event):
        if event == "final":
            return
        channel.send(event)
        if event in ("merging", "builder"):
            channel.recv()

    forge.on_merge = observe
    code, result = queue.execute(ws, forge, observe, base=target)
    channel.send((code, result, forge.events))


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.context = multiprocessing.get_context("spawn")

    def start(self, n, target="agent", behind=0, conflict=False):
        channel, child = self.context.Pipe()
        proc = self.context.Process(target=worker, args=(self.ws, n, child, target, behind, conflict))
        proc.start()
        child.close()
        self.addCleanup(channel.close)
        self.addCleanup(proc.join, 5)
        self.addCleanup(proc.kill)
        self.assertEqual(self.receive(channel), "spec")
        return channel

    def receive(self, channel):
        self.assertTrue(channel.poll(15), "派工逾時")
        return channel.recv()

    def next_stage(self, channel):
        event = self.receive(channel)
        while event == "spec":
            event = self.receive(channel)
        return event

    def finish(self, channel):
        channel.send("continue")
        outcome = self.next_stage(channel)
        self.assertIsInstance(outcome, tuple, outcome)
        code, result, events = outcome
        self.assertEqual(code, 0, result)
        return [e for e in events if e != "compare"]

    def test_conflict_releases_before_builder_finishes(self):
        first = self.start(8, behind=1, conflict=True)
        self.assertEqual(self.next_stage(first), "builder")
        second = self.start(7)
        self.assertEqual(self.next_stage(second), "merging")
        self.assertEqual(self.finish(second), ["suite-a", "final-a", "merge"])

    def test_other_target_syncs_and_merges_while_first_holds_lock(self):
        first = self.start(8)
        self.assertEqual(self.next_stage(first), "merging")
        other = self.start(7, target="milestone/v1.2.0", behind=1)
        self.assertEqual(self.next_stage(other), "merging")
        self.assertEqual(queue.since(self.finish(other), "sync"), ["sync", "suite-b", "final-b", "merge"])

    def test_clean_sync_leaves_return_counts_at_zero(self):
        forge = queue.Forge(7, 12, 1)
        code, result = queue.execute(self.ws, forge)
        self.assertEqual(code, 0, result)
        state = json.loads(Path(self.ws, ".box/lead-7.state.json").read_text())
        self.assertEqual((state.get("fix_rounds", 0), state.get("sync_rounds", 0)), (0, 0))

    def test_base_advancing_during_final_syncs_and_retests_before_merge(self):
        forge = queue.Forge(7, 12, 0)

        def observe(event):
            if event == "final" and forge.head == "a" * 40:
                forge.behind = 2

        code, result = queue.execute(self.ws, forge, observe, patch_id_fn=lambda: "same")
        stages = [e for e in forge.events if e.startswith(("suite-", "final-")) or e == "merge"]
        self.assertEqual([e for e in stages if e != "suite-b"], ["suite-a", "final-a", "suite-c", "merge"], stages)
        self.assertIn("sync", forge.events)
        self.assertEqual(code, 0, result)

    def test_watch_detects_stall_again_after_waiting_ends(self):
        first = self.start(8)
        self.assertEqual(self.next_stage(first), "merging")
        second = self.start(7)
        queue.QueueTest.queued(self, 7)
        premature = second.poll(1)
        monitor = queue.watch.WatchTest()
        monitor.ws, monitor.report = self.ws, None
        monitor.state = str(Path(self.ws, "state.json"))
        queue.watch.running().save(monitor.state)
        monitor.herdr = queue.watch.FakeHerdr({"i7-claude-lead": queue.watch.WORK})
        monitor.poll(100)
        waiting = monitor.poll(3700)
        self.finish(first)
        self.assertEqual(self.next_stage(second), "merging")
        monitor.poll(3701)
        self.assertIn("#7 疑似卡住", monitor.poll(7400))
        self.assertNotIn("#7 疑似卡住", waiting)
        self.assertFalse(premature, "前一個 PR 尚未合併，第二個 PR 就進入合併")
