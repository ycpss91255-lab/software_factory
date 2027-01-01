import multiprocessing
from pathlib import Path
import re
import time
import unittest

import _paths
import test_final_gate_queue as queue


def worker(ws, n, channel, running):
    forge = queue.Forge(n, n + 5, 0)
    forge.running = running

    def observe(event):
        if event == "final":
            return
        channel.send(event)
        if event == "running":
            forge.running = False
        elif event == "merging":
            channel.recv()

    forge.on_merge = observe
    while True:
        try:
            code, result = queue.execute(ws, forge, observe)
            break
        except queue.lead_run.Waiting as wait:
            if wait.reason != "running":
                raise
    channel.send((code, result, forge.events))


class ExitTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.context = multiprocessing.get_context("spawn")

    def start(self, n, running=False):
        channel, child = self.context.Pipe()
        proc = self.context.Process(target=worker, args=(self.ws, n, child, running))
        proc.start()
        child.close()
        self.addCleanup(channel.close)
        self.addCleanup(proc.join, 5)
        self.addCleanup(proc.kill)
        self.assertEqual(self.receive(channel), "spec")
        return proc, channel

    def receive(self, channel):
        self.assertTrue(channel.poll(30), "派工逾時")
        return channel.recv()

    def finish(self, channel):
        channel.send("continue")
        outcome = self.receive(channel)
        self.assertIsInstance(outcome, tuple, outcome)
        code, result, events = outcome
        self.assertEqual(code, 0, result)
        self.assertEqual(events[-1], "merge")

    def test_running_final_finishes_before_merge_and_next_pr_waits(self):
        _, first = self.start(8, running=True)
        self.assertEqual(self.receive(first), "running")
        self.assertEqual(self.receive(first), "merging")
        _, second = self.start(7)
        queue.QueueTest.queued(self, 7)
        self.assertFalse(second.poll(1), "前一個 PR 尚未合併，第二個 PR 就進入合併")
        self.finish(first)
        self.assertEqual(self.receive(second), "merging")
        self.finish(second)

    def test_watch_detects_stall_after_waiter_is_killed(self):
        _, first = self.start(8)
        self.assertEqual(self.receive(first), "merging")
        waiter, second = self.start(7)
        state = Path(self.ws, ".box/lead-7.state.json")
        deadline = time.monotonic() + 30
        while not re.search(r"\b13\b", state.read_text()):
            self.assertLess(time.monotonic(), deadline, "狀態沒有顯示等待的 PR")
            time.sleep(0.05)
        self.assertFalse(second.poll(), "前一個 PR 尚未合併，第二個 PR 就進入合併")
        monitor = queue.watch.WatchTest()
        monitor.ws, monitor.report = self.ws, None
        monitor.state = str(Path(self.ws, "state.json"))
        queue.watch.running().save(monitor.state)
        monitor.herdr = queue.watch.FakeHerdr({"i7-claude-lead": queue.watch.WORK})
        monitor.poll(100)
        self.assertNotIn("#7 疑似卡住", monitor.poll(3700))
        waiter.kill()
        waiter.join(5)
        self.assertFalse(waiter.is_alive())
        monitor.poll(3701)
        self.assertIn("#7 疑似卡住", monitor.poll(7400))
