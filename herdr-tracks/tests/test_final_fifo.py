import multiprocessing
from multiprocessing.connection import wait
import os
import signal
import unittest

import _paths
import test_final_gate_queue as gate


class FinalFIFO(unittest.TestCase):
    setUp = gate.QueueTest.setUp
    start = gate.QueueTest.start
    receive = gate.QueueTest.receive
    finish = gate.QueueTest.finish

    def hold(self, mode="pass"):
        _, owner = self.start(90, mode)
        self.assertEqual(self.receive(owner), "final")
        return owner

    def enqueue(self, n):
        proc, channel = self.start(n)
        self.assertFalse(channel.poll(0.35), f"#{n} 提前派工")
        return proc, channel

    def stop(self, proc):
        proc.kill()
        proc.join(5)
        self.assertFalse(proc.is_alive())

    def check_order(self, owner, queue):
        first = next(iter(queue.values()))
        os.kill(first[0].pid, signal.SIGSTOP)
        try:
            self.finish(owner)
            wait([ch for _, ch in list(queue.values())[1:]], timeout=0.6)
        finally:
            os.kill(first[0].pid, signal.SIGCONT)
        remaining = {ch: n for n, (_, ch) in queue.items()}
        actual = []
        while remaining:
            ready = wait(remaining, timeout=15)
            self.assertTrue(ready, f"等待逾時，已派工 {actual}")
            channel = ready[0]
            self.assertEqual(self.receive(channel), "final")
            actual.append(remaining.pop(channel))
            self.finish(channel)
        self.assertEqual(actual, list(queue))

    def test_five_waiters_after_killed_front(self):
        owner = self.hold()
        front, _ = self.enqueue(31)
        queue = {n: self.enqueue(n) for n in (24, 12, 36, 17, 29)}
        self.stop(front)
        self.check_order(owner, queue)

    def test_same_head_keeps_position(self):
        owner = self.hold()
        original, _ = self.enqueue(41)
        later = self.enqueue(42)
        self.stop(original)
        restarted = self.enqueue(41)
        self.check_order(owner, {41: restarted, 42: later})

    def test_fixed_return_joins_tail(self):
        returned = self.hold("return")
        _, owner = self.enqueue(51)
        returned.send("continue")
        self.assertEqual(self.receive(returned), "builder")
        self.assertEqual(self.receive(owner), "final")
        first, earlier = self.enqueue(52)
        returned.send("continue")
        self.assertEqual(self.receive(returned), "spec")
        self.assertFalse(returned.poll(0.35))
        os.kill(first.pid, signal.SIGSTOP)
        try:
            self.finish(owner)
            premature = returned.poll(0.6)
        finally:
            os.kill(first.pid, signal.SIGCONT)
        self.assertFalse(premature, "修正後的 PR 超過已排隊的 #52")
        self.assertEqual(self.receive(earlier), "final")
        self.finish(earlier)
        self.assertEqual(self.receive(returned), "final")
