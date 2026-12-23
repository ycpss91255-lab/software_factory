import multiprocessing
import sys
import unittest

import _paths
import test_final_gate_queue as queue


def worker(ws, n, channel, running):
    forge = queue.Forge(n, n + 5, 0)
    forge.running = running

    def observe(event):
        channel.send(event)
        if event == "running":
            forge.running = False
        elif event == "final":
            channel.recv()

    try:
        code, result = queue.execute(ws, forge, observe)
    except queue.lead_run.Waiting:
        sys.exit(4)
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

    def test_running_final_is_polled_until_merge_before_next_pr(self):
        _, first = self.start(8, running=True)
        self.assertEqual(self.receive(first), "final")
        first.send("continue")
        self.assertEqual(self.receive(first), "running")
        _, second = self.start(7)
        if second.poll(2):
            self.fail(f"前一個 PR 仍在把關，第二個 PR 已派工 {second.recv()}")
        self.assertEqual(self.receive(first), "final")
        self.finish(first)
        self.assertEqual(self.receive(second), "final")
        self.finish(second)
